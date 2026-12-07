"""Exercise HHOLOVE through Home Assistant using synthetic cloud responses."""

from asyncio import Barrier, gather, timeout
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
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
INPUT = {CONF_EMAIL: "owner@example.test", CONF_PASSWORD: "test-password"}
DEVICE = {
    "deviceId": "mock-box",
    "deviceStatus": "online",
    "summary": {"totalToiletCount": 2},
}
VISITS = "sensor.hholove_litter_box_daily_visit_count"
CONNECTIVITY = "binary_sensor.hholove_litter_box_cloud_connectivity"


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


@pytest.mark.parametrize("refresh_user_id", [123, 456])
async def test_persistent_auth_failure_reauthenticates_same_entry(
    hass, aioclient_mock, refresh_user_id
):
    """An unauthorized retry or a renewal for another user triggers reauthentication."""
    entry = await setup_entry(hass, aioclient_mock, DEVICE)
    aioclient_mock.post(TODAY, status=401)
    aioclient_mock.post(
        REFRESH,
        json={"success": True, "data": {"userId": refresh_user_id, "newToken": "next"}},
    )
    await refresh(hass, entry)
    expected = [TODAY, REFRESH, TODAY] if refresh_user_id == 123 else [TODAY, REFRESH]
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
