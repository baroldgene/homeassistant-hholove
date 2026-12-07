"""Exercise HHOLOVE through Home Assistant using synthetic cloud responses."""

from asyncio import Barrier, gather, timeout
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMockResponse,
)
from yarl import URL

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

DOMAIN = "hholove"
LOGIN = "https://api.hhopla.com/user/v2/login_v2"
REFRESH = "https://api.hhopla.com/user/v2/refreshToken"
TODAY = "https://api.hhopla.com/restroom/enter/today/toiletForAllInOne"
DAY_DETAIL = "https://api.hhopla.com/restroom/enter/toilet/detail/dayForAllInOne"
INPUT = {CONF_EMAIL: "owner@example.test", CONF_PASSWORD: "test-password"}
DEVICE = {
    "deviceId": "mock-box",
    "deviceStatus": "online",
    "summary": {"totalToiletCount": 2},
}
VISITS = "sensor.hholove_litter_box_daily_visit_count"
CONNECTIVITY = "binary_sensor.hholove_litter_box_cloud_connectivity"
LAST_CLEANED = "sensor.hholove_litter_box_last_cleaned"
STATUS = "sensor.hholove_litter_box_status"
BOX_WITH_HISTORY = {**DEVICE, "deviceUuid": "mock-box-uuid"}


@pytest.fixture
def hass_config_dir(tmp_path):
    """Mount the integration in a temporary Home Assistant config directory."""
    (tmp_path / "custom_components").symlink_to(
        Path(__file__).resolve().parents[1] / "custom_components",
        target_is_directory=True,
    )
    return str(tmp_path)


def mock_login(cloud):
    cloud.post(
        LOGIN,
        json={"success": True, "data": {"userId": 123, "token": "test-token"}},
    )


def mock_feed(cloud, *devices):
    cloud.post(TODAY, json={"success": True, "data": {"deviceList": list(devices)}})


def mock_history(cloud, records_by_day):
    async def respond(method, url, body):
        day = body["date"]
        assert body == {
            "uuid": "mock-box-uuid",
            "date": day,
            "zoneId": "America/Denver",
        }
        record_group = {"restroomDetail": records_by_day[day]}
        return AiohttpClientMockResponse(
            method,
            url,
            json={
                "success": True,
                "data": {
                    "date": day,
                    "deviceList": [
                        {
                            "deviceUuid": "other-box",
                            "catActList": [
                                {
                                    "restroomDetail": [
                                        {
                                            "dpCode": "clean",
                                            "dpValue": "finish",
                                            "timestamp": 1795071540000,
                                        }
                                    ]
                                }
                            ],
                        },
                        {"deviceUuid": "mock-box-uuid", "catActList": [record_group]},
                    ],
                },
            },
        )

    cloud.post(DAY_DETAIL, side_effect=respond)


def completed_cleaning(when):
    return {
        "dpCode": "clean",
        "dpValue": "finish",
        "timestamp": int(when.timestamp() * 1000),
    }


async def setup_entry(hass, cloud, *devices):
    mock_login(cloud)
    mock_feed(cloud, *devices)
    entry = MockConfigEntry(domain=DOMAIN, unique_id="123", data=INPUT)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    cloud.clear_requests()
    return entry


async def refresh(hass, entry):
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


async def test_config_flow_and_scheduled_update(hass, aioclient_mock):
    """An initially empty account keeps polling and discovers devices by ID."""
    hass.config.time_zone = "America/Denver"
    mock_login(aioclient_mock)
    mock_feed(aioclient_mock)

    form = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert form["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(form["flow_id"], INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    entry = result["result"]
    assert entry.state is ConfigEntryState.LOADED
    assert entry.unique_id == "123"
    assert hass.states.get(VISITS) is None

    login, setup_login, first_feed = aioclient_mock.mock_calls
    assert login == setup_login
    assert login[2] == {"mail": INPUT[CONF_EMAIL], "password": INPUT[CONF_PASSWORD]}
    assert "Authorization" not in login[3]
    assert first_feed[2] == {
        "zoneId": "America/Denver",
        "userId": "123",
        "requiredUserId": 123,
    }
    assert first_feed[3]["H-TimeZoneId"] == "America/Denver"

    aioclient_mock.clear_requests()
    mock_feed(aioclient_mock, DEVICE)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=10, seconds=1))
    await hass.async_block_till_done()
    assert aioclient_mock.call_count == 1
    assert hass.states.get(VISITS).state == "2"
    assert hass.states.get(CONNECTIVITY).state == "on"

    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, "mock-box"), entry.entry_id
    )
    registry = er.async_get(hass)
    assert registry.async_get(VISITS).device_id == device.id
    assert registry.async_get(CONNECTIVITY).device_id == device.id
    assert registry.async_get(VISITS).unique_id == "mock-box_daily_visit_count"
    assert registry.async_get(CONNECTIVITY).unique_id == "mock-box_cloud_connectivity"


@pytest.mark.parametrize(
    "failed_response",
    [
        {"status": 503},
        {"json": {"success": 1, "data": {}}},
        {"json": {"success": True, "data": {"deviceList": {}}}},
    ],
)
async def test_zero_and_reported_offline(hass, aioclient_mock, failed_response):
    """A successful feed can report zero visits and a disconnected box."""
    entry = await setup_entry(
        hass,
        aioclient_mock,
        {**DEVICE, "deviceStatus": "offline", "summary": {"totalToiletCount": 0}},
    )
    assert hass.states.get(VISITS).state == "0"
    assert hass.states.get(CONNECTIVITY).state == "off"

    aioclient_mock.post(TODAY, **failed_response)
    await refresh(hass, entry)
    assert hass.states.get(VISITS).state == "unavailable"
    assert hass.states.get(CONNECTIVITY).state == "unavailable"


@pytest.mark.parametrize(
    "devices", [({"deviceId": "mock-box", "deviceStatus": "sleeping"},), ()]
)
async def test_missing_data(hass, aioclient_mock, devices):
    """Missing fields and missing devices produce unknown states."""
    entry = await setup_entry(hass, aioclient_mock, DEVICE)
    mock_feed(aioclient_mock, *devices)
    await refresh(hass, entry)
    assert hass.states.get(VISITS).state == "unknown"
    assert hass.states.get(CONNECTIVITY).state == "unknown"


async def test_status_uses_apk_values_from_matching_tuya_device(
    hass, aioclient_mock, monkeypatch
):
    """Only a matching live Tuya device can supply the operating state."""
    await setup_entry(hass, aioclient_mock, DEVICE)
    state = hass.states.get(STATUS)
    assert state.name == "HHOLOVE litter box Status"
    assert state.state == "unknown"
    assert state.attributes["device_class"] == "enum"
    values = {
        "satnd_by": "idle",
        "clump": "clumping",
        "clean": "cleaning",
        "empty": "emptying",
        "sleep": "sleep",
        "cat_inside": "cat_inside",
    }
    assert state.attributes["options"] == list(values.values())

    device = SimpleNamespace(
        product_id="other-model", online=True, set_up=True, status={"state": "clean"}
    )
    manager = SimpleNamespace(device_map={"mock-box": device})
    tuya_entry = SimpleNamespace(runtime_data=SimpleNamespace(manager=manager))
    loaded_entries = hass.config_entries.async_loaded_entries
    monkeypatch.setattr(
        hass.config_entries,
        "async_loaded_entries",
        lambda domain: [tuya_entry] if domain == "tuya" else loaded_entries(domain),
    )

    async_dispatcher_send(hass, "tuya_entry_update_mock-box", ["state"], None)
    await hass.async_block_till_done()
    assert hass.states.get(STATUS).state == "unknown"

    device.product_id = "uksandhg0oisxein"
    for raw, expected in values.items():
        device.status["state"] = raw
        async_dispatcher_send(hass, "tuya_entry_update_mock-box", ["state"], None)
        await hass.async_block_till_done()
        assert hass.states.get(STATUS).state == expected

    device.status["state"] = "unexpected"
    async_dispatcher_send(hass, "tuya_entry_update_mock-box", ["state"], None)
    await hass.async_block_till_done()
    assert hass.states.get(STATUS).state == "unknown"

    device.online = False
    device.status["state"] = "clean"
    async_dispatcher_send(hass, "tuya_entry_update_mock-box", None, None)
    await hass.async_block_till_done()
    assert hass.states.get(STATUS).state == "unknown"
    assert aioclient_mock.call_count == 0


async def test_last_cleaned_backfill_rollover_and_restore(
    hass, aioclient_mock, monkeypatch
):
    """Keep the latest finish, including one from the end of the previous local day."""
    hass.config.time_zone = "America/Denver"
    now = datetime.fromisoformat("2026-11-19T07:05:00+00:00")
    monkeypatch.setattr(dt_util, "now", lambda timezone=None: now.astimezone(timezone))
    latest = datetime.fromisoformat("2026-11-19T06:55:00+00:00")
    mock_history(
        aioclient_mock,
        {
            "2026-11-19": [],
            "2026-11-18": [
                completed_cleaning(latest),
                completed_cleaning(latest - timedelta(minutes=5)),
                {
                    **completed_cleaning(latest + timedelta(minutes=1)),
                    "dpCode": "alarm",
                },
                {
                    **completed_cleaning(latest + timedelta(minutes=2)),
                    "dpValue": "start",
                },
                {
                    "dpCode": "clean",
                    "dpValue": "finish",
                    "timestamp": "not-a-timestamp",
                },
            ],
        },
    )
    entry = await setup_entry(hass, aioclient_mock, BOX_WITH_HISTORY)
    state = hass.states.get(LAST_CLEANED)
    assert state.attributes["device_class"] == "timestamp"
    assert state.state == latest.isoformat()

    mock_feed(aioclient_mock, BOX_WITH_HISTORY)
    mock_history(aioclient_mock, {"2026-11-19": []})
    await refresh(hass, entry)
    assert aioclient_mock.call_count == 2
    assert hass.states.get(LAST_CLEANED).state == latest.isoformat()

    now += timedelta(days=1)
    latest += timedelta(days=1, minutes=3)
    aioclient_mock.clear_requests()
    mock_feed(aioclient_mock, BOX_WITH_HISTORY)
    mock_history(
        aioclient_mock, {"2026-11-20": [], "2026-11-19": [completed_cleaning(latest)]}
    )
    await refresh(hass, entry)
    assert hass.states.get(LAST_CLEANED).state == latest.isoformat()

    now += timedelta(days=2)
    aioclient_mock.clear_requests()
    mock_login(aioclient_mock)
    mock_feed(aioclient_mock, BOX_WITH_HISTORY)
    mock_history(aioclient_mock, {"2026-11-22": [], "2026-11-21": []})
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(LAST_CLEANED).state == latest.isoformat()


async def test_day_history_failure_preserves_feed_entities(hass, aioclient_mock):
    """A failure in day history makes only the timestamp sensor unavailable."""
    aioclient_mock.post(DAY_DETAIL, status=503)
    await setup_entry(hass, aioclient_mock, BOX_WITH_HISTORY)
    assert hass.states.get(LAST_CLEANED).state == "unavailable"
    assert hass.states.get(VISITS).state == "2"
    assert hass.states.get(CONNECTIVITY).state == "on"


async def test_renewal_retries_once_and_reuses_the_new_token(hass, aioclient_mock):
    """A 401 triggers one renewal and a feed retry using the replacement token."""
    entry = await setup_entry(hass, aioclient_mock, DEVICE)
    denied = AiohttpClientMockResponse("POST", URL(TODAY), status=401)
    accepted = AiohttpClientMockResponse(
        "POST", URL(TODAY), json={"success": True, "data": {"deviceList": [DEVICE]}}
    )
    aioclient_mock.post(TODAY, side_effect=AsyncMock(side_effect=[denied, accepted]))
    aioclient_mock.post(
        REFRESH, json={"success": True, "data": {"userId": 123, "newToken": "next"}}
    )
    await refresh(hass, entry)

    first, renewal, retry = aioclient_mock.mock_calls
    assert [str(call[1]) for call in (first, renewal, retry)] == [TODAY, REFRESH, TODAY]
    assert renewal[2] is None
    assert first[2] == retry[2]
    for call, token in (
        (first, "test-token"),
        (renewal, "test-token"),
        (retry, "next"),
    ):
        assert call[3]["Authorization"] == call[3]["X-Token"] == token
        assert call[3]["X-User-Id"] == "123"
    assert hass.states.get(VISITS).state == "2"

    aioclient_mock.clear_requests()
    mock_feed(aioclient_mock, DEVICE)
    await refresh(hass, entry)
    assert aioclient_mock.call_count == 1
    assert aioclient_mock.mock_calls[0][3]["Authorization"] == "next"


async def test_concurrent_reads_share_renewal(hass, aioclient_mock):
    """Two reads rejected with the old token share one renewal."""
    from custom_components.hholove.api import HholoveClient

    mock_login(aioclient_mock)
    client = HholoveClient(async_get_clientsession(hass))
    await client.async_login(INPUT[CONF_EMAIL], INPUT[CONF_PASSWORD], "America/Denver")

    denied = AiohttpClientMockResponse("POST", URL(TODAY), status=401)
    accepted = AiohttpClientMockResponse(
        "POST", URL(TODAY), json={"success": True, "data": {"deviceList": [DEVICE]}}
    )
    replies = iter((denied, denied, accepted, accepted))
    both_reads = Barrier(2)

    async def respond(*_args):
        reply = next(replies)
        if reply is denied:
            await both_reads.wait()
        return reply

    aioclient_mock.post(TODAY, side_effect=respond)
    aioclient_mock.post(
        REFRESH, json={"success": True, "data": {"userId": 123, "newToken": "next"}}
    )
    async with timeout(2):
        first, second = await gather(
            client.async_today("America/Denver"), client.async_today("America/Denver")
        )
    assert first == second
    assert first["mock-box"].visits == 2
    assert [str(call[1]) for call in aioclient_mock.mock_calls] == [
        LOGIN,
        TODAY,
        TODAY,
        REFRESH,
        TODAY,
        TODAY,
    ]


@pytest.mark.parametrize("renewal_accepted", [False, True])
async def test_expired_session_recovers_with_stored_credentials(
    hass, aioclient_mock, renewal_accepted
):
    """A failed renewal or renewed session triggers one sign-in and read retry."""
    entry = await setup_entry(hass, aioclient_mock, DEVICE)
    denied = AiohttpClientMockResponse("POST", URL(TODAY), status=401)
    accepted = AiohttpClientMockResponse(
        "POST", URL(TODAY), json={"success": True, "data": {"deviceList": [DEVICE]}}
    )
    responses = [denied, denied, accepted] if renewal_accepted else [denied, accepted]
    aioclient_mock.post(TODAY, side_effect=AsyncMock(side_effect=responses))
    if renewal_accepted:
        aioclient_mock.post(
            REFRESH,
            json={"success": True, "data": {"userId": 123, "newToken": "renewed"}},
        )
    else:
        aioclient_mock.post(REFRESH, status=401)
    aioclient_mock.post(
        LOGIN, json={"success": True, "data": {"userId": 123, "token": "signed-in"}}
    )
    await refresh(hass, entry)

    calls = aioclient_mock.mock_calls
    expected = [TODAY, REFRESH, TODAY] if renewal_accepted else [TODAY, REFRESH]
    assert [str(call[1]) for call in calls] == [*expected, LOGIN, TODAY]
    assert calls[-2][2] == {"mail": INPUT[CONF_EMAIL], "password": INPUT[CONF_PASSWORD]}
    assert "Authorization" not in calls[-2][3]
    assert calls[-1][3]["Authorization"] == "signed-in"
    assert hass.states.get(VISITS).state == "2"
    assert not hass.config_entries.flow.async_progress_by_handler(
        DOMAIN, match_context={"source": SOURCE_REAUTH}
    )


@pytest.mark.parametrize(
    "refresh_user_id, login_status", [(123, 401), (456, 401), (123, 200)]
)
async def test_persistent_auth_failure_reauthenticates_same_entry(
    hass, aioclient_mock, refresh_user_id, login_status
):
    """A rejected sign-in or fresh session triggers Home Assistant reauthentication."""
    entry = await setup_entry(hass, aioclient_mock, DEVICE)
    aioclient_mock.post(TODAY, status=401)
    aioclient_mock.post(
        REFRESH,
        json={"success": True, "data": {"userId": refresh_user_id, "newToken": "next"}},
    )
    aioclient_mock.post(
        LOGIN,
        status=login_status,
        json={"success": True, "data": {"userId": 123, "token": "new-login"}},
    )
    await refresh(hass, entry)
    expected = [TODAY, REFRESH, TODAY] if refresh_user_id == 123 else [TODAY, REFRESH]
    expected.append(LOGIN)
    if login_status == 200:
        expected.append(TODAY)
    assert [str(call[1]) for call in aioclient_mock.mock_calls] == expected
    assert hass.states.get(CONNECTIVITY).state == "unavailable"
    (form,) = hass.config_entries.flow.async_progress_by_handler(
        DOMAIN, match_context={"source": SOURCE_REAUTH}
    )
    assert form["step_id"] == "reauth_confirm"

    aioclient_mock.clear_requests()
    mock_login(aioclient_mock)
    mock_feed(aioclient_mock, DEVICE)
    credentials = {**INPUT, CONF_PASSWORD: "new-test-password"}
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], credentials
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert hass.config_entries.async_entries(DOMAIN) == [entry]
    assert entry.data == credentials
    assert hass.states.get(CONNECTIVITY).state == "on"


async def test_tuya_companion_registers_a_linked_device(hass, aioclient_mock):
    """HHOLOVE owns its device page and sends Clean via Smart Control."""
    from asyncio import Event
    from unittest.mock import patch

    from custom_components.hholove.tuya_api import TuyaError

    now = dt_util.utcnow()
    device_id = "synthetic_l1"
    base = f"https://openapi.tuyaus.com/v1.0/end-user/devices/{device_id}"
    aioclient_mock.get(
        f"{base}/detail",
        json={
            "success": True,
            "result": {
                "device_id": device_id,
                "online": True,
                "properties": {
                    "state": "satnd_by",
                    "alarm": 16,
                    "lock": False,
                    "completion_of_cleaning": "1manual_clean",
                    "cat_toileting_record": "AA8AAA==",
                },
            },
        },
    )
    aioclient_mock.post(f"{base}/shadow/properties/issue", json={"success": True})
    tuya_entry = MockConfigEntry(domain="tuya", state=ConfigEntryState.LOADED)
    tuya_entry.add_to_hass(hass)
    tuya_entry.runtime_data = SimpleNamespace(
        manager=SimpleNamespace(
            device_map={
                device_id: SimpleNamespace(product_id="uksandhg0oisxein"),
            }
        )
    )
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=tuya_entry.entry_id,
        identifiers={("tuya", device_id)},
        name="Synthetic L1",
    )
    registry = er.async_get(hass)
    former_button = registry.async_get_or_create(
        "button", "template", "hholove_l1_tuya_clean"
    )
    tuya_status = registry.async_get_or_create(
        "sensor",
        "tuya",
        f"tuya.{device_id}status",
        device_id=device.id,
        config_entry=tuya_entry,
    )

    async def idle_events(client):
        await Event().wait()
        yield None

    with patch("custom_components.hholove.tuya_api.SmartControl.events", idle_events):
        form = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        assert form["type"] is FlowResultType.MENU
        form = await hass.config_entries.flow.async_configure(
            form["flow_id"], {"next_step_id": "tuya"}
        )
        assert {marker.schema for marker in form["data_schema"].schema} == {
            "tuya_api_key"
        }
        result = await hass.config_entries.flow.async_configure(
            form["flow_id"],
            {"tuya_api_key": "sk-AZfake"},
        )
        await hass.async_block_till_done()
        entry = result["result"]
        assert entry.state is ConfigEntryState.LOADED

        hholove_device = entry.runtime_data.device
        assert hholove_device.config_entry_id == entry.entry_id
        assert hholove_device.id != device.id
        linked_devices = dr.async_get(hass).async_get_devices(
            identifiers={("tuya", device_id)}
        )
        assert {linked.id for linked in linked_devices} == {device.id, hholove_device.id}
        entities = er.async_entries_for_config_entry(registry, entry.entry_id)
        assert {entity.device_id for entity in entities} == {hholove_device.id}
        assert registry.async_get(tuya_status.entity_id).device_id == device.id
        assert registry.async_get(tuya_status.entity_id).hidden_by is None
        old = registry.async_get(former_button.entity_id)
        assert (
            old.device_id == device.id
            and old.hidden_by == er.RegistryEntryHider.INTEGRATION
        )
        by_key = {
            entity.unique_id.removeprefix(f"tuya_{device_id}_"): entity.entity_id
            for entity in entities
        }
        assert hass.states.get(by_key["status"]).state == "standby"
        assert hass.states.get(by_key["alarm_16"]).state == "on"
        assert hass.states.get(by_key["daily_visits"]).state == "unknown"
        assert hass.states.get(by_key["last_visit_duration"]).state == "15"
        assert hass.states.get(by_key["reported_cleaning_type"]).state == "manual"
        assert hass.states.get(by_key["cat_toileting_record"]).state == "unknown"
        assert (
            hass.states.get(by_key["completion_of_cleaning"]).attributes[
                "last_reported_cleaning_type"
            ]
            == "manual"
        )
        await hass.services.async_call(
            "button", "press", {"entity_id": by_key["clean"]}, blocking=True
        )
        assert aioclient_mock.mock_calls[-1][2] == {"properties": '{"clean": true}'}

        entry.runtime_data._on_event(
            {
                "eventType": "devicePropertyChange",
                "data": {
                    "status": [
                        {
                            "code": "cat_toileting_record",
                            "time": int(now.timestamp() * 1000),
                            "value": "AB4AAA==",
                        },
                        {
                            "code": "completion_of_cleaning",
                            "time": int(now.timestamp() * 1000),
                            "value": "1manual_clean",
                        },
                    ]
                },
            }
        )
        assert hass.states.get(by_key["daily_visits"]).state == "1"
        assert (
            hass.states.get(by_key["completion_of_cleaning"]).attributes["event_type"]
            == "manual"
        )
        assert float(hass.states.get(by_key["average_visit_duration"]).state) == 30
        assert (
            hass.states.get(by_key["daily_visits"]).attributes["complete_today"]
            is False
        )

        coordinator = entry.runtime_data
        visit_event = by_key["cat_toileting_record"]
        cleaning_event = by_key["completion_of_cleaning"]
        refresh_target = {"entity_id": by_key["refresh_data"]}
        reported_visit = hass.states.get(visit_event).state
        reported_cleaning = hass.states.get(cleaning_event).state
        snapshot = dict(coordinator.data)
        with patch.object(
            coordinator.client, "snapshot", AsyncMock(side_effect=snapshot.copy)
        ) as read:
            await coordinator.async_refresh()
            assert hass.states.get(visit_event).state == reported_visit
            assert hass.states.get(cleaning_event).state == reported_cleaning

            snapshot.update(
                cat_toileting_record="AC0AAA==",
                completion_of_cleaning="0automatic_cleaning",
            )
            await hass.services.async_call(
                "button", "press", refresh_target, blocking=True
            )

            visit = hass.states.get(visit_event)
            assert visit.state != reported_visit
            assert visit.attributes["duration_seconds"] == 45
            assert "observed_at" in visit.attributes
            assert "occurred_at" not in visit.attributes
            cleaning = hass.states.get(cleaning_event)
            assert cleaning.state != reported_cleaning
            assert cleaning.attributes["event_type"] == "automatic"
            assert "observed_at" in cleaning.attributes
            assert hass.states.get(by_key["daily_visits"]).state == "2"
            assert hass.states.get(by_key["average_visit_duration"]).state == "37.5"

            await coordinator.async_refresh()
            assert hass.states.get(visit_event).state == visit.state
            assert hass.states.get(cleaning_event).state == cleaning.state

            read.side_effect = [TuyaError("Test snapshot unavailable"), snapshot.copy()]
            with pytest.raises(HomeAssistantError, match="Could not refresh data"):
                await hass.services.async_call(
                    "button", "press", refresh_target, blocking=True
                )
            assert hass.states.get(by_key["status"]).state == "unavailable"
            await hass.services.async_call(
                "button", "press", refresh_target, blocking=True
            )
            assert hass.states.get(by_key["status"]).state == "standby"

        assert await hass.config_entries.async_unload(entry.entry_id)
        assert registry.async_get(former_button.entity_id).device_id is None
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.runtime_data.device.id == hholove_device.id
        assert hass.states.get(by_key["daily_visits"]).state == "2"
        assert hass.states.get(visit_event).state == visit.state
        assert hass.states.get(cleaning_event).state == cleaning.state
        last_visit = hass.states.get(by_key["last_visit"])
        assert last_visit.attributes["timestamp_source"] == "observed_at"
        requests_before_reset = aioclient_mock.call_count
        await hass.services.async_call(
            DOMAIN,
            "factory_reset",
            {"device_id": hholove_device.id, "confirm": True},
            blocking=True,
        )
        assert aioclient_mock.mock_calls[requests_before_reset][2] == {
            "properties": '{"reset": true}'
        }
        assert await hass.config_entries.async_unload(entry.entry_id)
        tuya_entry._async_set_state(hass, ConfigEntryState.NOT_LOADED, None)


async def test_tuya_project_import_reads_all_report_pages(hass, monkeypatch):
    """The history client authenticates and reads both pages before advancing."""
    from custom_components.hholove.tuya_api import ProjectHistory, SmartControl

    smart = SmartControl(async_get_clientsession(hass), "sk-AZfake", "synthetic_l1")
    project = ProjectHistory(
        smart.session, smart.device_id, "example-client", "example-secret", "AZ"
    )
    report = {
        "event_time": 1_797_000_010_000,
        "code": "completion_of_cleaning",
        "value": "1manual_clean",
    }
    get = AsyncMock(
        side_effect=[
            {"result": {"access_token": "test-token", "expire_time": 3600}},
            {
                "result": {
                    "device_id": "synthetic_l1",
                    "logs": [report],
                    "has_more": True,
                    "last_row_key": "next",
                }
            },
            {"result": {"device_id": "synthetic_l1", "logs": [], "has_more": False}},
        ]
    )
    monkeypatch.setattr(project, "_get", get)
    assert await project.reports(1_797_000_000_000, 1_797_000_020_000) == [report]
    assert get.await_args_list[0].kwargs["authenticated"] is False
    assert "last_row_key=next" in get.await_args_list[-1].args[0]


async def test_tuya_single_existing_visit_is_a_saved_observation(hass, monkeypatch):
    """One reported visit with a duration can populate history and the average."""
    from custom_components.hholove import tuya
    from custom_components.hholove.tuya_entities import sensors

    client = SimpleNamespace(
        device_id="synthetic_l1",
        snapshot=AsyncMock(
            return_value={"online": True, "cleaning_count": 1, "cleaning_duration": 32}
        ),
    )
    monkeypatch.setattr(tuya, "build_clients", lambda *_: (client, None))
    entry = MockConfigEntry(domain=DOMAIN, state=ConfigEntryState.SETUP_IN_PROGRESS)
    entry.add_to_hass(hass)
    coordinator = tuya.TuyaCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    coordinator.device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("tuya", client.device_id)}
    )
    by_key = {sensor.key: sensor for sensor in sensors(coordinator)}
    assert by_key["average_visit_duration"].native_value == 32
    assert (
        by_key["last_visit"].extra_state_attributes["timestamp_source"] == "observed_at"
    )
    await coordinator.stop()

    coordinator = tuya.TuyaCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    assert coordinator.today_visits == [32]
    await coordinator.stop()


async def test_tuya_local_uses_the_existing_key_with_no_setup_fields(
    hass, monkeypatch, aioclient_mock
):
    """Local setup uses the mapped Tuya device, with writes only after a button press."""
    from asyncio import Event
    from unittest.mock import MagicMock

    from homeassistant.config_entries import SOURCE_RECONFIGURE

    from custom_components.hholove import tuya_lan
    from custom_components.hholove.tuya_api import SmartControl

    device_id = "synthetic_local_l1"
    fake_key = "0123456789abcdef"
    tuya_entry = MockConfigEntry(domain="tuya", state=ConfigEntryState.LOADED)
    tuya_entry.add_to_hass(hass)
    tuya_entry.runtime_data = SimpleNamespace(
        manager=SimpleNamespace(
            device_map={
                device_id: SimpleNamespace(
                    product_id="uksandhg0oisxein",
                    local_key=fake_key,
                    ip="203.0.113.50",
                ),
            }
        )
    )
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=tuya_entry.entry_id,
        identifiers={("tuya", device_id)},
        name="Local L1",
    )
    opened = []

    def open_device(*args, **kwargs):
        socket = MagicMock(real_local_key=fake_key.encode(), cmd_retcode=0)
        socket.status.return_value = {
            "dps": {
                "105": 0,
                "106": 0,
                "108": "satnd_by",
                "109": False,
                "111": 0,
                "114": False,
                "117": 0,
            }
        }
        opened.append((socket, args, kwargs))
        return socket

    async def idle_local_events(client):
        await Event().wait()
        yield None

    monkeypatch.setattr(tuya_lan, "_L1Device", open_device)
    monkeypatch.setattr(
        tuya_lan.scanner,
        "devices",
        MagicMock(
            return_value={
                device_id: {
                    "ip": "192.168.10.50",
                    "version": "3.5",
                    "productKey": "uksandhg0oisxein",
                },
            }
        ),
    )
    monkeypatch.setattr(tuya_lan.LocalControl, "events", idle_local_events)
    monkeypatch.setattr(SmartControl, "events", idle_local_events)
    try:
        form = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            form["flow_id"],
            {"next_step_id": "tuya_local"},
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        entry = result["result"]
        assert entry.state is ConfigEntryState.LOADED
        assert "tuya_api_key" not in entry.data and "local_host" not in entry.data
        assert fake_key not in str(entry.data)
        hholove_device = entry.runtime_data.device
        assert hholove_device.id != device.id
        assert hholove_device.identifiers == device.identifiers
        entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        assert {entity.device_id for entity in entities} == {hholove_device.id}
        by_key = {
            entity.unique_id.removeprefix(f"tuya_{device_id}_"): entity.entity_id
            for entity in entities
        }
        assert hass.states.get(by_key["status"]).state == "standby"
        assert hass.states.get(by_key["reported_visit_count"]).state == "0"
        assert hass.states.get(by_key["daily_visits"]).state == "0"
        assert hass.states.get(by_key["last_visit_duration"]).state == "0"
        assert hass.states.get(by_key["average_visit_duration"]).state == "0"
        assert hass.states.get(by_key["last_visit"]).state == "unknown"
        visit_event = hass.states.get(by_key["cat_toileting_record"])
        assert visit_event.attributes["reported_visit_count"] == 0
        assert visit_event.attributes["last_reported_duration_seconds"] == 0
        assert hass.states.get(by_key["reported_cleaning_type"]).state == "automatic"
        cleaning_event = hass.states.get(by_key["completion_of_cleaning"])
        assert cleaning_event.attributes["last_reported_cleaning_type"] == "automatic"
        assert cleaning_event.state == "unknown"
        assert len(opened) == 2
        for socket, args, kwargs in opened:
            assert args == (device_id, "192.168.10.50", fake_key)
            assert kwargs["send_retry_limit"] == 0
            socket.set_value.assert_not_called()

        coordinator = entry.runtime_data
        scheduled_refresh = coordinator._unsub_refresh
        opened[-1][0].status.return_value["dps"].update(
            {"105": 1, "106": 27, "109": True, "114": True}
        )
        coordinator._on_event(
            {
                "eventType": "devicePropertyChange",
                "data": {"status": [{"code": "buzzer", "value": True}]},
            }
        )
        assert hass.states.get(by_key["buzzer"]).state == "on"
        assert hass.states.get(by_key["lock"]).state == "off"
        assert coordinator._unsub_refresh is scheduled_refresh
        coordinator._publish()
        assert coordinator._unsub_refresh is scheduled_refresh
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
        await hass.async_block_till_done()
        assert hass.states.get(by_key["lock"]).state == "on"
        assert hass.states.get(by_key["daily_visits"]).state == "1"
        assert hass.states.get(by_key["last_visit_duration"]).state == "27"
        first_visit = hass.states.get(by_key["cat_toileting_record"])
        assert first_visit.attributes["duration_seconds"] == 27
        observed = dt_util.parse_datetime(first_visit.attributes["observed_at"])
        coordinator._on_event(
            {
                "eventType": "devicePropertyChange",
                "data": {
                    "status": [
                        {
                            "code": "cat_toileting_record",
                            "time": coordinator.timestamp(observed),
                            "value": "ABsAAA==",
                        }
                    ]
                },
            }
        )
        last_visit = hass.states.get(by_key["last_visit"])
        assert last_visit.attributes["timestamp_source"] == "occurred_at"
        assert len(last_visit.attributes["recent_activity"]) == 1
        assert hass.states.get(by_key["cat_toileting_record"]).state == first_visit.state

        opened[-1][0].status.return_value["dps"].update({"105": 2, "106": 39})
        reads = opened[-1][0].status.call_count
        await hass.services.async_call(
            "button", "press", {"entity_id": by_key["refresh_data"]}, blocking=True
        )
        assert opened[-1][0].status.call_count == reads + 1
        second_visit = hass.states.get(by_key["cat_toileting_record"])
        assert second_visit.state != first_visit.state
        assert "duration_seconds" not in second_visit.attributes
        assert hass.states.get(by_key["last_visit_duration"]).state == "unknown"
        average = hass.states.get(by_key["average_visit_duration"])
        assert float(average.state) == 39
        assert average.attributes["source"] == "device"
        assert average.attributes["sample_count"] == 2
        assert average.attributes["complete_today"] is True
        opened[-1][0].set_value.assert_not_called()

        await hass.services.async_call(
            "button", "press", {"entity_id": by_key["clean"]}, blocking=True
        )
        opened[-1][0].set_value.assert_called_once_with(107, True)
        await hass.services.async_call(
            "button", "press", {"entity_id": by_key["empty"]}, blocking=True
        )
        assert opened[-1][0].set_value.call_args.args == (121, True)
        aioclient_mock.get(
            f"https://openapi.tuyaus.com/v1.0/end-user/devices/{device_id}/detail",
            json={
                "success": True,
                "result": {
                    "device_id": device_id,
                    "online": True,
                    "properties": {"state": "sleep"},
                },
            },
        )
        form = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
        )
        form = await hass.config_entries.flow.async_configure(
            form["flow_id"], {"next_step_id": "tuya"}
        )
        assert {marker.schema for marker in form["data_schema"].schema} == {
            "tuya_api_key"
        }
        result = await hass.config_entries.flow.async_configure(
            form["flow_id"], {"tuya_api_key": "sk-AZfake"}
        )
        assert result["reason"] == "reconfigure_successful"
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED
        assert hass.states.get(by_key["status"]).state == "sleeping"
        assert isinstance(entry.runtime_data.client, SmartControl)
        assert hass.states.get(by_key["daily_visits"]).state == "2"
        average = hass.states.get(by_key["average_visit_duration"])
        assert float(average.state) == 27
        assert average.attributes["source"] == "visit_records"
        assert average.attributes["sample_count"] == 1
        opened[-1][0].close.assert_called_once()
        assert await hass.config_entries.async_unload(entry.entry_id)
    finally:
        tuya_entry._async_set_state(hass, ConfigEntryState.NOT_LOADED, None)


async def test_lan_keeps_the_report_that_arrives_before_a_command_reply(hass):
    """The LAN listener receives activity even when it arrives during a write."""
    from unittest.mock import MagicMock

    import tinytuya

    from custom_components.hholove.tuya_lan import LocalControl

    client = LocalControl(hass, "test-entry", "test-box", None)
    device = MagicMock()
    client._socket = device

    def send(*_args):
        device.raw_recv = [SimpleNamespace(cmd=tinytuya.STATUS)]
        device.cmd_retcode = None
        return {"dps": {"117": "1manual_clean"}}

    def receive():
        device.raw_recv = [SimpleNamespace(cmd=tinytuya.CONTROL_NEW)]
        device.cmd_retcode = 0

    device.set_value.side_effect = send
    device.receive.side_effect = receive

    await client.command("clean", True)
    _, properties = await hass.async_add_executor_job(client._receive)
    assert properties == {"completion_of_cleaning": "1manual_clean"}
    device.set_value.assert_called_once_with(107, True)
    device.receive.assert_called_once()

    device.status.return_value = {"dps": {"117": "1manual_clean"}}
    device.raw_recv = [SimpleNamespace(cmd=tinytuya.DP_QUERY_NEW)]
    assert client._read_status(device, capture=True) == properties
    assert not client._reports
