"""Coordinate an L1 paired with Tuya Smart."""

import asyncio
import logging
from base64 import b64decode
from binascii import Error as Base64Error
from datetime import datetime, timedelta
from time import monotonic_ns
from zoneinfo import ZoneInfo

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import CONF_LOCAL_HOST, CONF_TUYA_ENTRY, DOMAIN, L1_PRODUCT_ID
from .tuya_lan import LocalConnectionError, LocalControl

_LOGGER = logging.getLogger(__name__)
_COMPLETIONS = {
    "0automatic_cleaning": "automatic",
    "1manual_clean": "manual",
    "2empty": "empty",
}
_ACTIVITY_CODES = {"cat_toileting_record", "completion_of_cleaning"}
_VISIT_CODE = "cat_toileting_record"
_VISIT_OBSERVATIONS = "visit_observed_since"
CLEANING_TYPES = tuple(_COMPLETIONS.values())

type TuyaConfigEntry = ConfigEntry[TuyaCoordinator]


def decode_visit(value: object) -> tuple[int, int] | None:
    """Read the duration and raw weight from the L1's four-byte visit report."""
    if not isinstance(value, str) or len(value) != 8:
        return None
    try:
        raw = b64decode(value, validate=True)
    except (Base64Error, ValueError):
        return None
    if len(raw) != 4:
        return None
    duration = int.from_bytes(raw[:2], "big")
    if not 1 <= duration <= 1800:
        return None
    return duration, int.from_bytes(raw[2:], "big")


def cleaning_type(value: object) -> str | None:
    """Translate the L1's cleaning completion type."""
    return _COMPLETIONS.get(value) if isinstance(value, str) else None


def reported_visit_count(data: dict) -> int | None:
    value = data.get("cleaning_count")
    return value if type(value) is int and 0 <= value <= 60 else None


def reported_average_visit_duration(data: dict) -> int | None:
    """Read DP 106, provisionally interpreted as the daily average."""
    value = data.get("cleaning_duration")
    return value if type(value) is int and 0 <= value <= 1800 else None


def l1_devices(hass: HomeAssistant) -> dict[str, tuple[str, str, str]]:
    """Find registry devices independently confirmed by the built-in Tuya integration."""
    registry = dr.async_get(hass)
    devices = {}
    for entry in hass.config_entries.async_loaded_entries("tuya"):
        manager = getattr(getattr(entry, "runtime_data", None), "manager", None)
        if manager is None:
            continue
        for device_id, device in manager.device_map.items():
            if device.product_id != L1_PRODUCT_ID:
                continue
            if match := registry.async_get_device_by_identifier(
                ("tuya", device_id), entry.entry_id
            ):
                devices[match.id] = (
                    entry.entry_id,
                    device_id,
                    match.name_by_user or match.name or "Open-Top L1",
                )
    return devices


class TuyaCoordinator(DataUpdateCoordinator[dict]):
    """Share local state, commands and activity across the L1's entities."""

    device: dr.DeviceEntry

    def __init__(self, hass: HomeAssistant, entry: TuyaConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=30),
        )
        self.client = LocalControl(
            hass,
            entry.data[CONF_TUYA_ENTRY],
            entry.data[CONF_DEVICE_ID],
            entry.data.get(CONF_LOCAL_HOST),
        )
        self.zone = ZoneInfo(hass.config.time_zone)
        self.store = Store(hass, 1, f"{DOMAIN}.tuya_activity.{entry.entry_id}")
        self.activity: dict[str, dict[int, int | str | None]] = {
            _VISIT_CODE: {},
            _VISIT_OBSERVATIONS: {},
            "completion_of_cleaning": {},
            "visit_weight_raw": {},
        }
        self._activity_changed = False
        self._push_revision: dict[str, int] = {}
        self._push_values: dict = {}
        self._push_times: dict[str, int] = {}
        self._snapshot_started = 0
        self._snapshot_at = 0
        self._snapshot_activity: dict[str, object] = {}
        self._visit_counter: tuple[int, int] | None = None
        self.observed_activity: dict[str, tuple[int, int | str]] = {}
        self._connected_since: int | None = None
        self._command_lock = asyncio.Lock()
        self._listen_task: asyncio.Task | None = None

    @staticmethod
    def timestamp(when: datetime) -> int:
        return int(when.timestamp() * 1000)

    @property
    def midnight(self) -> int:
        return self.timestamp(
            dt_util.now(self.zone).replace(hour=0, minute=0, second=0, microsecond=0)
        )

    @property
    def today_complete(self) -> bool:
        return (
            self._connected_since is not None and self._connected_since <= self.midnight
        )

    @property
    def today_visits(self) -> list[int | None]:
        midnight = self.midnight
        return [
            value
            for time, value in self.activity[_VISIT_CODE].items()
            if time >= midnight and (value is None or type(value) is int)
        ]

    def latest(
        self, code: str, *, cleaned: bool = False
    ) -> tuple[int, int | str | None] | None:
        return max(
            (
                (time, value)
                for time, value in self.activity[code].items()
                if not cleaned or value in ("automatic", "manual")
            ),
            default=None,
        )

    async def _async_setup(self) -> None:
        if saved := await self.store.async_load():
            for code, samples in self.activity.items():
                samples.update(
                    {int(time): value for time, value in saved.get(code, {}).items()}
                )

    def visit_time_attribute(self, time: int) -> str:
        if time in self.activity[_VISIT_OBSERVATIONS]:
            return "observed_at"
        return "occurred_at"

    def _record(self, code: str, time: int, value: object) -> None:
        if code not in _ACTIVITY_CODES:
            return
        samples = self.activity[code]
        observations = self.activity[_VISIT_OBSERVATIONS]
        if time in samples and (code != _VISIT_CODE or time not in observations):
            return
        if code == _VISIT_CODE:
            if (visit := decode_visit(value)) is None:
                return
            duration, weight = visit
            for observed_at, since in observations.items():
                if time == observed_at or (
                    isinstance(since, int)
                    and since < time < observed_at
                    and samples[observed_at] in (None, duration)
                ):
                    del observations[observed_at]
                    del samples[observed_at]
                    break
            if weight:
                self.activity["visit_weight_raw"][time] = weight
            value = duration
        else:
            value = cleaning_type(value)
        if value is not None:
            samples[time] = value
            self._activity_changed = True

    def _serialize(self) -> dict:
        return {
            code: {str(time): value for time, value in samples.items()}
            for code, samples in self.activity.items()
        }

    def _schedule_save(self) -> None:
        if self._activity_changed:
            self._activity_changed = False
            self.store.async_delay_save(self._serialize, 5)

    async def _async_update_data(self) -> dict:
        started = monotonic_ns()
        try:
            data = await self.client.snapshot()
        except LocalConnectionError as err:
            raise UpdateFailed(str(err)) from None
        if data.get("online") is True:
            self._observe_activity(data, started)
            self._schedule_save()
        data.update(
            {
                code: self._push_values[code]
                for code, revision in self._push_revision.items()
                if revision > started
            }
        )
        return data

    def _observe_activity(self, data: dict, started: int) -> None:
        observed_at = max(self.timestamp(dt_util.utcnow()), self._snapshot_at + 1)
        count = reported_visit_count(data)
        for code in _ACTIVITY_CODES & data.keys():
            value = data[code]
            reading: int | str | None
            if code == _VISIT_CODE:
                visit = decode_visit(value)
                reading = visit[0] if visit else None
            else:
                reading = cleaning_type(value)
            if reading is None:
                continue
            had_value = code in self._snapshot_activity
            previous = self._snapshot_activity.get(code)
            self._snapshot_activity[code] = value
            if not had_value or value == previous:
                continue
            revision = self._push_revision.get(code, 0)
            if revision > started or (
                revision > self._snapshot_started and self._push_values[code] == value
            ):
                continue
            if code != _VISIT_CODE:
                self.observed_activity[code] = observed_at, reading
            elif count is None and isinstance(reading, int):
                self._record_observed_visit(observed_at, self._snapshot_at, reading)

        if count is not None and self._push_revision.get("cleaning_count", 0) <= started:
            self._observe_visit_count(data, count, observed_at)
        self._snapshot_started = started
        self._snapshot_at = observed_at

    def _observe_visit_count(self, data: dict, count: int, observed_at: int) -> None:
        previous = self._visit_counter
        if previous is None:
            if count != 1:
                self._visit_counter = observed_at, count
                return
            # A single reported visit can supply the day's average on startup.
            since = self.midnight - 1
        else:
            since, old_count = previous
            if count < old_count or since < self.midnight:
                self._visit_counter = observed_at, count
                return
            if count == old_count:
                return

        duration = None
        if visit := decode_visit(data.get(_VISIT_CODE)):
            duration = visit[0]
        elif count == 1:
            duration = reported_average_visit_duration(data) or None
        self._record_observed_visit(observed_at, since, duration)
        self._visit_counter = observed_at, count

    def _record_observed_visit(
        self, observed_at: int, since: int, duration: int | None
    ) -> None:
        visits = self.activity[_VISIT_CODE]
        if any(since < stamp <= observed_at for stamp in visits):
            return
        self.activity[_VISIT_OBSERVATIONS][observed_at] = since
        visits[observed_at] = duration
        self._activity_changed = True

    @callback
    def _publish(self, *_args) -> None:
        if self.last_update_success:
            self.async_update_listeners()

    @callback
    def _on_report(self, time: int, properties: dict) -> None:
        changes = {}
        for code, value in properties.items():
            self._record(code, time, value)
            if time < self._push_times.get(code, 0):
                continue
            self._push_times[code] = time
            changes[code] = value
        self._schedule_save()
        if changes:
            self._push_values.update(changes)
            revision = monotonic_ns()
            self._push_revision.update(dict.fromkeys(changes, revision))
            # A push can omit properties, so keep the next snapshot scheduled.
            self.data = {**self.data, **changes}
            self.last_update_success = True
            self.async_update_listeners()

    async def _listen(self) -> None:
        delay = 5
        while True:
            try:
                async for event in self.client.events():
                    if event is None:
                        self._connected_since = self.timestamp(dt_util.utcnow())
                        delay = 5
                        await self.async_request_refresh()
                    else:
                        self._on_report(*event)
            except LocalConnectionError as err:
                self._connected_since = None
                _LOGGER.debug("Local litter box listener stopped: %s", err)
                if self.last_update_success:
                    await self.async_refresh()
            finally:
                self._connected_since = None
                self._publish()
            await asyncio.sleep(delay)
            delay = min(delay * 2, 300)

    def start(self, entry: TuyaConfigEntry) -> None:
        entry.async_on_unload(
            async_track_time_change(
                self.hass,
                self._publish,
                hour=0,
                minute=0,
                second=0,
            )
        )
        self._listen_task = entry.async_create_background_task(
            self.hass, self._listen(), "HHOLOVE local updates"
        )

    async def stop(self) -> None:
        if self._listen_task is not None:
            self._listen_task.cancel()
            await asyncio.gather(self._listen_task, return_exceptions=True)
        await self.client.close()
        if any(self.activity.values()):
            await self.store.async_save(self._serialize())

    async def press(self, code: str, value: bool | int) -> None:
        async with self._command_lock:
            if not self.last_update_success or self.data.get("online") is not True:
                raise HomeAssistantError(
                    "The litter box is offline or its connection is unavailable"
                )
            try:
                await self.client.command(code, value)
            except LocalConnectionError as err:
                raise HomeAssistantError(str(err)) from None
        await self.async_request_refresh()
