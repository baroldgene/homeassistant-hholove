"""Exercise HHOLOVE in Home Assistant with mocked local devices."""

from contextlib import aclosing
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

DOMAIN = "hholove"


@pytest.fixture
def hass_config_dir(tmp_path):
    """Mount the integration in a temporary Home Assistant config directory."""
    (tmp_path / "custom_components").symlink_to(
        Path(__file__).resolve().parents[1] / "custom_components",
        target_is_directory=True,
    )
    return str(tmp_path)


async def test_setup_requires_a_tuya_device(hass):
    """Setup stops with Tuya instructions when no supported device is linked."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_tuya_device"


@pytest.mark.parametrize("reachable", [True, False])
async def test_listener_checks_reachability_after_disconnect(hass, monkeypatch, reachable):
    """Only a failed recovery read makes a listener disconnect visible."""
    from asyncio import CancelledError, Event, create_task, wait_for
    from contextlib import suppress

    from custom_components.hholove import tuya
    from custom_components.hholove.tuya_lan import LocalConnectionError

    standby = {"online": True, "state": "satnd_by"}
    recovery = (
        {"online": True, "state": "sleep"}
        if reachable
        else LocalConnectionError("Could not read the L1 over the local network")
    )

    async def events():
        yield coordinator.timestamp(dt_util.utcnow()), {"state": "satnd_by"}
        raise LocalConnectionError("The local litter box connection was lost")

    read = AsyncMock(side_effect=[standby, recovery])
    client = SimpleNamespace(snapshot=read, events=events, close=AsyncMock())
    monkeypatch.setattr(tuya, "LocalControl", lambda *_: client)
    entry = MockConfigEntry(
        domain=DOMAIN,
        state=ConfigEntryState.SETUP_IN_PROGRESS,
        data={"tuya_entry_id": "test-entry", "device_id": "test-box"},
    )
    entry.add_to_hass(hass)
    coordinator = tuya.TuyaCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    refreshed = Event()
    availability = []

    def record_availability():
        availability.append(coordinator.last_update_success)
        if read.await_count == 2:
            refreshed.set()

    unsubscribe = coordinator.async_add_listener(record_availability)
    listener = create_task(coordinator._listen())
    try:
        await wait_for(refreshed.wait(), timeout=5)
        assert read.await_count == 2
        assert availability[0] is True
        assert all(availability) is reachable
        assert coordinator.last_update_success is reachable
        if reachable:
            assert coordinator.data["state"] == "sleep"
    finally:
        unsubscribe()
        listener.cancel()
        with suppress(CancelledError):
            await listener
        await coordinator.stop()


async def test_tuya_companion_registers_a_linked_device(hass):
    """HHOLOVE owns its device page and sends Clean to the local client."""
    from asyncio import Event
    from unittest.mock import patch

    from custom_components.hholove.tuya_lan import LocalConnectionError, LocalControl

    now = dt_util.utcnow()
    device_id = "synthetic_l1"
    initial = {
        "online": True,
        "state": "satnd_by",
        "alarm": 16,
        "lock": False,
        "completion_of_cleaning": "1manual_clean",
        "cat_toileting_record": "AA8AAA==",
    }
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

    with (
        patch.object(LocalControl, "events", idle_events),
        patch.object(LocalControl, "snapshot", AsyncMock(side_effect=initial.copy)),
        patch.object(LocalControl, "command", AsyncMock()) as command,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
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
        command.assert_awaited_once_with("clean", True)

        entry.runtime_data._on_report(
            int(now.timestamp() * 1000),
            {
                "cat_toileting_record": "AB4AAA==",
                "completion_of_cleaning": "1manual_clean",
            },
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

            read.side_effect = [
                LocalConnectionError("Test snapshot unavailable"),
                snapshot.copy(),
            ]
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
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.runtime_data.device.id == hholove_device.id
        assert hass.states.get(by_key["daily_visits"]).state == "2"
        assert hass.states.get(visit_event).state == visit.state
        assert hass.states.get(cleaning_event).state == cleaning.state
        last_visit = hass.states.get(by_key["last_visit"])
        assert last_visit.attributes["timestamp_source"] == "observed_at"
        await hass.services.async_call(
            DOMAIN,
            "factory_reset",
            {"device_id": hholove_device.id, "confirm": True},
            blocking=True,
        )
        command.assert_awaited_with("reset", True)
        assert await hass.config_entries.async_unload(entry.entry_id)
        tuya_entry._async_set_state(hass, ConfigEntryState.NOT_LOADED, None)


async def test_tuya_single_existing_visit_is_a_saved_observation(hass, monkeypatch):
    """One reported visit with a duration can populate history and the average."""
    from custom_components.hholove import tuya
    from custom_components.hholove.tuya_entities import sensors

    client = SimpleNamespace(
        device_id="synthetic_l1",
        close=AsyncMock(),
        snapshot=AsyncMock(
            return_value={"online": True, "cleaning_count": 1, "cleaning_duration": 32}
        ),
    )
    monkeypatch.setattr(tuya, "LocalControl", lambda *_: client)
    entry = MockConfigEntry(
        domain=DOMAIN,
        state=ConfigEntryState.SETUP_IN_PROGRESS,
        data={"tuya_entry_id": "test-entry", "device_id": client.device_id},
    )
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


async def test_tuya_local_uses_the_existing_key_with_no_setup_fields(hass, monkeypatch):
    """Local setup uses the mapped Tuya device, with writes only after a button press."""
    from asyncio import Event, wait_for
    from unittest.mock import MagicMock

    from homeassistant.config_entries import SOURCE_RECONFIGURE

    from custom_components.hholove import tuya_lan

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
    initial_dps = {
        "105": 0,
        "106": 0,
        "108": "satnd_by",
        "109": False,
        "111": 0,
        "114": False,
        "117": 0,
    }

    def open_device(*args, **kwargs):
        socket = MagicMock(real_local_key=fake_key.encode(), cmd_retcode=0)
        socket.status.return_value = {"dps": initial_dps.copy()}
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
    try:
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        entry = result["result"]
        assert entry.state is ConfigEntryState.LOADED
        assert entry.data == {
            "device_id": device_id,
            "tuya_entry_id": tuya_entry.entry_id,
        }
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
        coordinator._on_report(
            coordinator.timestamp(dt_util.utcnow()), {"buzzer": True}
        )
        assert hass.states.get(by_key["buzzer"]).state == "on"
        assert hass.states.get(by_key["lock"]).state == "off"
        assert coordinator._unsub_refresh is scheduled_refresh
        coordinator._publish()
        assert coordinator._unsub_refresh is scheduled_refresh
        refreshed = Event()
        unsubscribe = coordinator.async_add_listener(refreshed.set)
        try:
            async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
            await wait_for(refreshed.wait(), timeout=5)
        finally:
            unsubscribe()
        assert hass.states.get(by_key["lock"]).state == "on"
        assert hass.states.get(by_key["daily_visits"]).state == "1"
        assert hass.states.get(by_key["last_visit_duration"]).state == "27"
        first_visit = hass.states.get(by_key["cat_toileting_record"])
        assert first_visit.attributes["duration_seconds"] == 27
        observed = dt_util.parse_datetime(first_visit.attributes["observed_at"])
        coordinator._on_report(
            coordinator.timestamp(observed), {"cat_toileting_record": "ABsAAA=="}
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
        old_socket = opened[-1][0]
        initial_dps.clear()
        initial_dps["108"] = "sleep"
        form = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
        )
        assert form["type"] is FlowResultType.FORM
        assert {marker.schema for marker in form["data_schema"].schema} == {
            "local_host"
        }
        form = await hass.config_entries.flow.async_configure(
            form["flow_id"], {"local_host": "203.0.113.50"}
        )
        assert form["errors"] == {"local_host": "invalid_local_host"}
        result = await hass.config_entries.flow.async_configure(
            form["flow_id"], {"local_host": "192.168.10.51"}
        )
        assert result["reason"] == "reconfigure_successful"
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED
        assert hass.states.get(by_key["status"]).state == "sleeping"
        assert entry.data["local_host"] == "192.168.10.51"
        assert opened[-1][1] == (device_id, "192.168.10.51", fake_key)
        old_socket.close.assert_called_once()
        assert hass.states.get(by_key["daily_visits"]).state == "2"
        average = hass.states.get(by_key["average_visit_duration"])
        assert float(average.state) == 27
        assert average.attributes["source"] == "visit_records"
        assert average.attributes["sample_count"] == 1
        assert await hass.config_entries.async_unload(entry.entry_id)
        opened[-1][0].close.assert_called_once()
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
    async with aclosing(client.events()) as events:
        assert await anext(events) is None
        _, properties = await anext(events)
    assert properties == {"completion_of_cleaning": "1manual_clean"}
    device.set_value.assert_called_once_with(107, True)
    device.receive.assert_called_once()

    device.status.return_value = {"dps": {"117": "1manual_clean"}}
    device.raw_recv = [SimpleNamespace(cmd=tinytuya.DP_QUERY_NEW)]
    assert client._read_status(device, capture=True) == properties
    assert not client._reports


def test_lan_heartbeat_keeps_receiving_reports(hass, monkeypatch):
    """Keep an idle session alive without swamping the device with polls."""
    from unittest.mock import MagicMock

    from custom_components.hholove import tuya_lan

    now = 100.0
    monkeypatch.setattr(tuya_lan, "monotonic", lambda: now)
    device = MagicMock()
    device.status.return_value = {"dps": {"108": "satnd_by"}}
    device.heartbeat.return_value = None
    device.receive.return_value = None
    client = tuya_lan.LocalControl(hass, "test-entry", "test-box", None)
    client._socket = device
    assert client._read_status(device) == {"state": "satnd_by"}
    now += 11
    assert client._receive() is None
    device.heartbeat.assert_not_called()

    now += 1
    device.receive.return_value = {"dps": {"117": "1manual_clean"}}
    _, properties = client._receive()
    assert properties == {"completion_of_cleaning": "1manual_clean"}
    device.heartbeat.assert_called_once_with()

    now += 1
    device.receive.return_value = None
    assert client._receive() is None
    device.heartbeat.assert_called_once_with()
    device.status.assert_called_once_with()
