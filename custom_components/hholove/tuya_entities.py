"""Native model-specific entities attached to the existing Tuya device."""

from collections.abc import Callable
from datetime import time
from statistics import mean

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.components.button import ButtonEntity
from homeassistant.components.event import EventEntity
from homeassistant.components.number import NumberEntity
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.components.switch import SwitchEntity
from homeassistant.components.time import TimeEntity
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import callback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .tuya import (
    CLEANING_TYPES,
    TuyaCoordinator,
    cleaning_type,
    decode_visit,
    reported_average_visit_duration,
    reported_visit_count,
)
from .tuya_lan import LocalControl

STATUS = {
    "satnd_by": "standby",
    "clump": "clumping",
    "clean": "cleaning",
    "empty": "emptying",
    "sleep": "sleeping",
    "cat_inside": "cat_inside",
}
ALARM_NAMES = {
    1: "Motor fault",
    2: "Cat safety alert",
    4: "Gear cover off",
    8: "Hopper out",
    16: "Waste bin full",
    32: "Cat sensor fault",
}
SWITCHES = {
    "sleeping_mode_switch": "Sleep mode",
    "lock": "Child lock",
    "kitten_mode": "Kitten mode",
    "indicator": "Indicator",
    "buzzer": "Buzzer",
    "fecal_tank_cleaning": "Waste bin cleaning reminder",
    "automatic_homing": "Automatic homing",
}
TIMES = {
    "sleeping_start_time": "Sleep start",
    "sleeping_end_time": "Sleep end",
    "reminder_time": "Reminder time",
}


class L1Entity(CoordinatorEntity[TuyaCoordinator]):
    """An entity whose device is owned by Home Assistant's Tuya entry."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: TuyaCoordinator, key: str, name: str) -> None:
        super().__init__(coordinator)
        self.device_entry = coordinator.device
        self._attr_unique_id = f"tuya_{coordinator.client.device_id}_{key}"
        self._attr_name = name
        self.key = key

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.get("online") is True

    @property
    def value(self):
        return self.coordinator.data.get(self.key)


class L1Button(L1Entity, ButtonEntity):
    """Send a single action to the device."""

    async def async_press(self) -> None:
        await self.coordinator.press(self.key, True)


class L1Switch(L1Entity, SwitchEntity):
    """A boolean setting reported by Tuya."""

    _attr_entity_category = EntityCategory.CONFIG

    @property
    def is_on(self) -> bool | None:
        return self.value if type(self.value) is bool else None

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.press(self.key, True)

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.press(self.key, False)


class L1Number(L1Entity, NumberEntity):
    """An integer configuration property with the L1's native range."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = 1
    _attr_native_step = 1

    def __init__(self, coordinator, key, name, maximum, unit) -> None:
        super().__init__(coordinator, key, name)
        self._attr_native_max_value = maximum
        self._attr_native_unit_of_measurement = unit

    @property
    def native_value(self) -> int | None:
        value = self.value
        return (
            value
            if type(value) is int and 1 <= value <= self.native_max_value
            else None
        )

    async def async_set_native_value(self, value: float) -> None:
        if not 1 <= value <= self.native_max_value or value != int(value):
            raise ValueError(
                "The litter box requires a whole number within the displayed range"
            )
        await self.coordinator.press(self.key, int(value))


class L1Time(L1Entity, TimeEntity):
    """A time of day in the device's minutes-since-midnight representation."""

    _attr_entity_category = EntityCategory.CONFIG

    @property
    def native_value(self) -> time | None:
        value = self.value
        if type(value) is int and 0 <= value <= 1440:
            return time(*divmod(value % 1440, 60))
        return None

    async def async_set_value(self, value: time) -> None:
        await self.coordinator.press(self.key, value.hour * 60 + value.minute)


class L1BinarySensor(L1Entity, BinarySensorEntity):
    """Read a cloud connectivity flag or one alarm bit."""

    def __init__(self, coordinator, key, name, bit=None) -> None:
        super().__init__(coordinator, key, name)
        self.bit = bit
        self._attr_device_class = (
            BinarySensorDeviceClass.CONNECTIVITY
            if bit is None
            else BinarySensorDeviceClass.PROBLEM
        )

    @property
    def available(self) -> bool:
        return (
            self.coordinator.last_update_success
            if self.bit is None
            else super().available
        )

    @property
    def is_on(self) -> bool | None:
        if self.bit is None:
            return self.value if type(self.value) is bool else None
        alarm = self.coordinator.data.get("alarm")
        return bool(alarm & self.bit) if type(alarm) is int and alarm >= 0 else None


class L1Sensor(L1Entity, SensorEntity):
    """A current property or a value derived from captured activity."""

    def __init__(
        self,
        coordinator,
        key: str,
        name: str,
        read: Callable,
        *,
        device_class=None,
        unit=None,
        history=False,
        diagnostic=False,
        options=None,
    ) -> None:
        super().__init__(coordinator, key, name)
        self.read = read
        self.history = history
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit
        if options is not None:
            self._attr_options = options
        if diagnostic:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        return self.history or super().available

    @property
    def native_value(self):
        return self.read(self.coordinator)

    @property
    def extra_state_attributes(self):
        if self.key == "average_visit_duration":
            count = reported_visit_count(self.coordinator.data)
            if _device_average(self.coordinator) is not None:
                return {"source": "device", "sample_count": count, "complete_today": True}
            samples = sum(visit is not None for visit in self.coordinator.today_visits)
            return {
                "source": "visit_records",
                "sample_count": samples,
                "complete_today": (
                    self.coordinator.today_complete if count is None else samples == count
                ),
            }
        if self.key == "daily_visits":
            return {"complete_today": self.coordinator.today_complete}
        if self.key in {"last_visit", "last_cleaned"}:
            visits = self.key == "last_visit"
            code = "cat_toileting_record" if visits else "completion_of_cleaning"
            field = "duration_seconds" if visits else "kind"
            samples = self.coordinator.activity[code]
            recent = sorted(samples, reverse=True)[:10]
            attributes = {
                "recent_activity": [
                    {
                        (
                            self.coordinator.visit_time_attribute(stamp)
                            if visits
                            else "occurred_at"
                        ): dt_util.utc_from_timestamp(stamp / 1000).isoformat(),
                        field: samples[stamp],
                    }
                    for stamp in recent
                ]
            }
            if visits and recent:
                attributes["timestamp_source"] = self.coordinator.visit_time_attribute(
                    recent[0]
                )
            return attributes
        return None


def _enum(coordinator: TuyaCoordinator) -> str | None:
    value = coordinator.data.get("state")
    return STATUS.get(value) if isinstance(value, str) else None


def _timestamp(coordinator: TuyaCoordinator, *, cleaned=False):
    code = "completion_of_cleaning" if cleaned else "cat_toileting_record"
    if sample := coordinator.latest(code, cleaned=cleaned):
        return dt_util.utc_from_timestamp(sample[0] / 1000)
    return None


def _visits(coordinator: TuyaCoordinator) -> int | None:
    if (
        coordinator.last_update_success
        and coordinator.data.get("online") is True
        and (reported := reported_visit_count(coordinator.data)) is not None
    ):
        return reported
    samples = coordinator.today_visits
    return len(samples) if samples or coordinator.today_complete else None


def _device_average(coordinator: TuyaCoordinator) -> int | None:
    if not coordinator.last_update_success or coordinator.data.get("online") is not True:
        return None
    value = reported_average_visit_duration(coordinator.data)
    if value != 0 and reported_visit_count(coordinator.data) == 0:
        return None
    return value


def _average(coordinator: TuyaCoordinator) -> float | None:
    if (reported := _device_average(coordinator)) is not None:
        return reported
    if samples := [visit for visit in coordinator.today_visits if visit is not None]:
        return round(mean(samples), 1)
    return None


def _text(coordinator: TuyaCoordinator, key: str) -> str | None:
    value = coordinator.data.get(key)
    return value if isinstance(value, str) and value else None


def _latest_value(coordinator: TuyaCoordinator, code: str):
    return sample[1] if (sample := coordinator.latest(code)) else None


def _reported_cleaning_type(coordinator: TuyaCoordinator) -> str | None:
    return cleaning_type(coordinator.data.get("completion_of_cleaning"))


def _last_visit_duration(coordinator: TuyaCoordinator) -> int | None:
    if visit := decode_visit(coordinator.data.get("cat_toileting_record")):
        return visit[0]
    count = reported_visit_count(coordinator.data)
    reported = reported_average_visit_duration(coordinator.data)
    if reported is not None and (count == 1 or (count == 0 and reported == 0)):
        return reported
    return _latest_value(coordinator, "cat_toileting_record")


def _last_visit_weight(coordinator: TuyaCoordinator) -> int | None:
    if visit := decode_visit(coordinator.data.get("cat_toileting_record")):
        return visit[1] or None
    return _latest_value(coordinator, "visit_weight_raw")


class L1ActivityEvent(L1Entity, EventEntity):
    """Expose newly observed activity as a native Home Assistant event entity."""

    def __init__(
        self, coordinator, key: str, name: str, event_types: list[str]
    ) -> None:
        super().__init__(coordinator, key, name)
        self._attr_event_types = event_types
        previous = coordinator.latest(key)
        self._last_time = previous[0] if previous else 0

    @property
    def extra_state_attributes(self):
        if self.key == "cat_toileting_record":
            attributes = {}
            if (count := reported_visit_count(self.coordinator.data)) is not None:
                attributes["reported_visit_count"] = count
            if (duration := _last_visit_duration(self.coordinator)) is not None:
                attributes["last_reported_duration_seconds"] = duration
            return attributes or None
        elif kind := _reported_cleaning_type(self.coordinator):
            return {"last_reported_cleaning_type": kind}
        return None

    @callback
    def _handle_coordinator_update(self) -> None:
        sample = self.coordinator.latest(self.key)
        time_attr = "occurred_at"
        if self.key == "cat_toileting_record" and sample is not None:
            time_attr = self.coordinator.visit_time_attribute(sample[0])
        observed = self.coordinator.observed_activity.get(self.key)
        if observed is not None and (sample is None or observed[0] > sample[0]):
            sample = observed
            time_attr = "observed_at"
        if sample is not None and sample[0] > self._last_time:
            timestamp, value = sample
            self._last_time = timestamp
            data = {
                time_attr: dt_util.utc_from_timestamp(timestamp / 1000).isoformat()
            }
            if self.key == "cat_toileting_record":
                if value is not None:
                    data["duration_seconds"] = value
                self._trigger_event("visit", data)
            else:
                self._trigger_event(value, data)
        super()._handle_coordinator_update()


def sensors(coordinator: TuyaCoordinator) -> list[L1Sensor]:
    return [
        L1Sensor(
            coordinator,
            "status",
            "Status",
            _enum,
            device_class=SensorDeviceClass.ENUM,
            options=list(STATUS.values()),
        ),
        L1Sensor(coordinator, "daily_visits", "Daily visits", _visits, history=True),
        L1Sensor(
            coordinator,
            "average_visit_duration",
            "Average visit duration",
            _average,
            device_class=SensorDeviceClass.DURATION,
            unit=UnitOfTime.SECONDS,
            history=True,
        ),
        L1Sensor(
            coordinator,
            "last_visit",
            "Last visit",
            _timestamp,
            device_class=SensorDeviceClass.TIMESTAMP,
            history=True,
        ),
        L1Sensor(
            coordinator,
            "last_visit_duration",
            "Last visit duration",
            _last_visit_duration,
            device_class=SensorDeviceClass.DURATION,
            unit=UnitOfTime.SECONDS,
            history=True,
        ),
        L1Sensor(
            coordinator,
            "last_cleaned",
            "Last cleaned",
            lambda c: _timestamp(c, cleaned=True),
            device_class=SensorDeviceClass.TIMESTAMP,
            history=True,
        ),
        L1Sensor(
            coordinator,
            "reported_cleaning_type",
            "Reported cleaning type",
            _reported_cleaning_type,
            device_class=SensorDeviceClass.ENUM,
            options=list(CLEANING_TYPES),
        ),
        L1Sensor(
            coordinator,
            "firmware",
            "Firmware",
            lambda c: _text(c, "firmware"),
            diagnostic=True,
        ),
        L1Sensor(
            coordinator,
            "serial_number",
            "Serial number",
            lambda c: _text(c, "sn"),
            diagnostic=True,
        ),
        L1Sensor(
            coordinator,
            "reported_visit_count",
            "Reported visit count",
            lambda c: reported_visit_count(c.data),
            diagnostic=True,
        ),
        L1Sensor(
            coordinator,
            "reported_visit_duration",
            "Reported visit duration",
            lambda c: reported_average_visit_duration(c.data),
            device_class=SensorDeviceClass.DURATION,
            unit=UnitOfTime.SECONDS,
            diagnostic=True,
        ),
        L1Sensor(
            coordinator,
            "visit_weight_raw",
            "Visit weight (raw)",
            _last_visit_weight,
            history=True,
            diagnostic=True,
        ),
    ]


def binary_sensors(coordinator: TuyaCoordinator) -> list[L1BinarySensor]:
    return [
        L1BinarySensor(
            coordinator,
            "online",
            "Local connectivity"
            if isinstance(coordinator.client, LocalControl)
            else "Cloud connectivity",
        ),
        *(
            L1BinarySensor(coordinator, f"alarm_{bit}", name, bit)
            for bit, name in ALARM_NAMES.items()
        ),
    ]
