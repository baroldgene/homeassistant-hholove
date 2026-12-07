"""Authenticated LAN transport for the Smart-paired Open-Top L1."""

import asyncio
import logging
from collections import deque
from collections.abc import AsyncIterator
from ipaddress import IPv4Address, IPv4Network, ip_address
from threading import Lock
from time import monotonic, time_ns

import tinytuya
from homeassistant.core import HomeAssistant
from tinytuya import scanner

from .const import L1_PRODUCT_ID

DP_CODES = (
    "clumping_duration",
    "sleeping_mode_switch",
    "sleeping_start_time",
    "sleeping_end_time",
    "cleaning_count",
    "cleaning_duration",
    "clean",
    "state",
    "lock",
    "kitten_mode",
    "alarm",
    "reset",
    "indicator",
    "buzzer",
    "cat_toileting_record",
    "fecal_tank_cleaning",
    "completion_of_cleaning",
    "automatic_homing",
    "reminder_cycle",
    "reminder_time",
    "empty",
    "sn",
)
_BY_ID = {str(index): code for index, code in enumerate(DP_CODES, 101)}
_BY_CODE = {code: int(dpid) for dpid, code in _BY_ID.items()}
_PRIVATE = tuple(
    IPv4Network(network)
    for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)
_VERSIONS = (3.5, 3.4, 3.3)
_STATUS_DPS = {"1": None, "108": None, "111": None}
_HEARTBEAT_INTERVAL = 12
_LOGGER = logging.getLogger(__name__)
_PROTOCOL_LOG = logging.getLogger(f"{__name__}.protocol")
_PROTOCOL_LOG.disabled = True


class LocalConnectionError(Exception):
    """The local device could not be reached or did not respond as expected."""


class LocalKeyUnavailable(LocalConnectionError):
    """The built-in Tuya integration has no usable key for the device."""


class _L1Device(tinytuya.Device):
    """Keep TinyTuya's debug messages containing LAN keys out of HA logs."""

    def _device_logger(self, logger):
        return _PROTOCOL_LOG


def private_address(value: object) -> str | None:
    """Accept only an IPv4 address on a private network."""
    if not isinstance(value, str):
        return None
    try:
        address = ip_address(value)
    except ValueError:
        return None
    if isinstance(address, IPv4Address) and any(
        address in network for network in _PRIVATE
    ):
        return str(address)
    return None


def normalize_dps(response: object) -> dict:
    """Translate numeric L1 datapoints to the names used by the entities."""
    if not isinstance(response, dict) or "Err" in response or "Error" in response:
        return {}
    values = response.get("dps")
    if not isinstance(values, dict):
        return {}
    properties = {
        code: value for dpid, value in values.items() if (code := _BY_ID.get(str(dpid)))
    }
    if type(state := properties.get("state")) is int and 0 <= state <= 5:
        properties["state"] = (
            "satnd_by",
            "clump",
            "clean",
            "empty",
            "sleep",
            "cat_inside",
        )[state]
    if type(kind := properties.get("completion_of_cleaning")) is int and 0 <= kind <= 2:
        properties["completion_of_cleaning"] = (
            "0automatic_cleaning",
            "1manual_clean",
            "2empty",
        )[kind]
    return properties


class LocalControl:
    """Use a single serialized TinyTuya connection without storing the LAN key."""

    def __init__(
        self, hass: HomeAssistant, entry_id: str, device_id: str, host: str | None
    ) -> None:
        self.hass = hass
        self.entry_id = entry_id
        self.device_id = device_id
        self.host = private_address(host)
        self._lock = Lock()
        self._socket: _L1Device | None = None
        self._address: str | None = None
        self._version: float | None = None
        self._last_request = 0.0
        self._reports: deque[tuple[int, dict]] = deque(maxlen=32)

    def _credentials(self) -> tuple[str, str | None]:
        entry = self.hass.config_entries.async_get_entry(self.entry_id)
        manager = getattr(getattr(entry, "runtime_data", None), "manager", None)
        device = manager.device_map.get(self.device_id) if manager is not None else None
        key = getattr(device, "local_key", None)
        if getattr(device, "product_id", None) != L1_PRODUCT_ID or not isinstance(
            key, str
        ):
            raise LocalKeyUnavailable(
                "The built-in Tuya integration did not provide a local key"
            )
        try:
            valid_key = len(key.encode("latin1")) == 16
        except UnicodeEncodeError:
            valid_key = False
        if not valid_key:
            raise LocalKeyUnavailable(
                "The built-in Tuya integration did not provide a local key"
            )
        return key, private_address(getattr(device, "ip", None))

    def _discover(self) -> dict:
        # Filter discovery to the selected ID without probing the subnet or reading a device file.
        results = scanner.devices(
            scantime=8,
            poll=False,
            byID=True,
            wantids=[self.device_id],
            tuyadevices=[{"id": self.device_id}],
            show_timer=False,
        )
        return results.get(self.device_id, {})

    def _close_socket(self) -> None:
        if self._socket is not None:
            self._socket.close()
            self._socket = None

    def _queue_status_report(self, device: _L1Device, response: object) -> bool:
        if not any(frame.cmd == tinytuya.STATUS for frame in device.raw_recv):
            return False
        if properties := normalize_dps(response):
            self._reports.append((time_ns() // 1_000_000, properties))
        return True

    def _read_status(self, device: _L1Device, *, capture: bool = False) -> dict:
        def read() -> dict:
            response = device.status()
            self._last_request = monotonic()
            if capture:
                self._queue_status_report(device, response)
            return normalize_dps(response)

        device.set_dpsUsed(dict(_STATUS_DPS))
        values = read()
        if values and device.dev_type == "device22":
            # Some firmware needs explicit requests small enough to fit one packet.
            for start in (101, 109, 117):
                requested = dict.fromkeys(
                    str(dpid) for dpid in range(start, min(start + 8, 123))
                )
                device.set_dpsUsed({"1": None, **requested})
                values.update(read())
        return values

    def _probe(self, address: str, key: str, versions: tuple[float, ...]) -> dict:
        for version in versions:
            device = _L1Device(
                self.device_id,
                address,
                key,
                version=version,
                persist=True,
                connection_timeout=2,
                connection_retry_limit=1,
                connection_retry_delay=0,
                send_retry_limit=0,
            )
            try:
                values = self._read_status(device)
            except (OSError, ValueError):
                values = {}
            if values and device.socket is not None:
                self._socket = device
                self._address = address
                self._version = version
                return values
            device.close()
        return {}

    def _snapshot(self, key: str, hint: str | None) -> dict:
        with self._lock:
            if self._socket is not None and self._socket.real_local_key == key.encode(
                "latin1"
            ):
                values = self._read_status(self._socket, capture=True)
                if values:
                    return {**values, "online": True}
            self._close_socket()

            address = self.host or self._address or hint
            if address is not None:
                versions = (self._version,) if self._version is not None else _VERSIONS
                if values := self._probe(address, key, versions):
                    return {**values, "online": True}

            if self.host is None:
                try:
                    discovered = self._discover()
                except OSError:
                    discovered = {}
                address = private_address(discovered.get("ip"))
                if address is not None and discovered.get("productKey") in (
                    None,
                    "",
                    L1_PRODUCT_ID,
                ):
                    try:
                        advertised = float(discovered.get("version", 0))
                    except (TypeError, ValueError):
                        advertised = 0
                    versions = (advertised,) if advertised in _VERSIONS else _VERSIONS
                    if values := self._probe(address, key, versions):
                        return {**values, "online": True}
            raise LocalConnectionError("Could not read the L1 over the local network")

    async def snapshot(self) -> dict:
        key, hint = self._credentials()
        try:
            return await self.hass.async_add_executor_job(self._snapshot, key, hint)
        except (OSError, ValueError):
            raise LocalConnectionError(
                "Could not read the L1 over the local network"
            ) from None

    def _send(self, code: str, value: bool | int) -> None:
        with self._lock:
            device = self._socket
            if device is None or device.socket is None:
                raise LocalConnectionError(
                    "The local litter box connection is unavailable"
                )
            response = device.set_value(_BY_CODE[code], value)
            self._last_request = monotonic()
            report = self._queue_status_report(device, response)
            for _ in range(3):
                if device.cmd_retcode is not None or not report:
                    break
                response = device.receive()
                report = self._queue_status_report(device, response)
            if device.cmd_retcode != 0 or (
                isinstance(response, dict)
                and ("Err" in response or "Error" in response)
            ):
                raise LocalConnectionError(
                    "The litter box did not acknowledge the local command"
                )

    async def command(self, code: str, value: bool | int) -> None:
        if code not in _BY_CODE:
            raise LocalConnectionError("Unknown local litter box property")
        try:
            await self.hass.async_add_executor_job(self._send, code, value)
        except (OSError, ValueError):
            raise LocalConnectionError(
                "The litter box did not acknowledge the local command"
            ) from None

    def _receive(self) -> tuple[int, dict] | None:
        with self._lock:
            if self._reports:
                return self._reports.popleft()
            if (device := self._socket) is None or device.socket is None:
                raise LocalConnectionError("The local litter box connection was lost")
            socket = device.socket
            device.set_socketTimeout(1)
            try:
                response = None
                if monotonic() - self._last_request >= _HEARTBEAT_INTERVAL:
                    response = device.heartbeat()
                    self._last_request = monotonic()
                if response is None and device.socket is socket:
                    response = device.receive()
            finally:
                device.set_socketTimeout(2)
            error = response.get("Err") if isinstance(response, dict) else None
            if device.socket is not socket or error is not None:
                _LOGGER.debug(
                    "Litter box LAN socket lost %.1f s after last request (TinyTuya code %s)",
                    monotonic() - self._last_request,
                    error if isinstance(error, str) and error.isdecimal() else "none",
                )
                self._close_socket()
                raise LocalConnectionError("The local litter box connection was lost")
            if properties := normalize_dps(response):
                return time_ns() // 1_000_000, properties
            return None

    async def events(self) -> AsyncIterator[tuple[int, dict] | None]:
        """Receive unsolicited datapoints, never count a snapshot as a visit."""
        if self._socket is None:
            await self.snapshot()
        yield None
        while True:
            try:
                report = await self.hass.async_add_executor_job(self._receive)
            except (OSError, ValueError):
                raise LocalConnectionError(
                    "Could not read local litter box updates"
                ) from None
            if report is not None:
                yield report
            else:
                await asyncio.sleep(0.1)

    def _close(self) -> None:
        with self._lock:
            self._close_socket()

    async def close(self) -> None:
        await self.hass.async_add_executor_job(self._close)
