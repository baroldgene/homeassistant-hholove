"""Async client for the global HHOLOVE activity API."""

from asyncio import Lock
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from aiohttp import ClientError, ClientSession, ClientTimeout

_BASE_URL = "https://api.hhopla.com"
_LOGIN = "/user/v2/login_v2"
_REFRESH = "/user/v2/refreshToken"
_TODAY = "/restroom/enter/today/toiletForAllInOne"
_DAY_DETAIL = "/restroom/enter/toilet/detail/dayForAllInOne"
_TIMEOUT = ClientTimeout(total=20)


class HholoveError(Exception):
    """A request or response could not be used."""


class HholoveAuthError(HholoveError):
    """The cloud rejected authentication."""


@dataclass(frozen=True)
class LitterBoxData:
    """Fields used by the entities for a single device."""

    visits: int | None
    online: bool | None
    uuid: str | None = None
    last_cleaned: datetime | None = None
    history_available: bool = False


class HholoveClient:
    """Read the daily feed using one in-memory account session."""

    def __init__(
        self,
        session: ClientSession,
        sign_in_again: Callable[[str], Awaitable[None]] | None = None,
    ) -> None:
        self._session = session
        self._sign_in_again = sign_in_again
        self._user_id: int | None = None
        self._token: str | None = None
        self._refresh_lock = Lock()

    async def _post(
        self,
        path: str,
        timezone: str,
        *,
        token: str | None = None,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        headers = {
            "Accept": "application/json",
            "H-TimeZoneId": timezone,
            "User-Agent": "hholove-history-prototype/0.1",
        }
        if token is not None:
            headers.update(
                {
                    "Authorization": token,
                    "X-Token": token,
                    "X-User-Id": str(self._user_id),
                }
            )

        try:
            async with self._session.post(
                f"{_BASE_URL}{path}",
                headers=headers,
                json=body,
                timeout=_TIMEOUT,
                allow_redirects=False,
            ) as response:
                if response.status == 401:
                    raise HholoveAuthError(f"{path} returned HTTP 401")
                if response.status != 200:
                    raise HholoveError(f"{path} returned HTTP {response.status}")
                payload = await response.json(content_type=None)
        except (ClientError, TimeoutError, ValueError):
            raise HholoveError(f"{path} failed or returned invalid JSON") from None

        if not isinstance(payload, dict) or payload.get("success") is not True:
            if (
                path in (_LOGIN, _REFRESH)
                and isinstance(payload, dict)
                and payload.get("success") is False
            ):
                raise HholoveAuthError(f"{path} was rejected")
            raise HholoveError(f"{path} did not report success")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise HholoveError(f"{path} returned an unexpected data shape")
        return data

    async def async_login(self, email: str, password: str, timezone: str) -> str:
        """Sign in and return the stable account ID."""
        account = await self._post(
            _LOGIN, timezone, body={"mail": email, "password": password}
        )
        try:
            user_id = int(str(account["userId"]))
            zone = str(account.get("zone", ""))
            mainland = zone.isdecimal() and int(zone) == 86
        except (KeyError, ValueError):
            raise HholoveError("Login response has invalid account fields") from None
        token = account.get("token")
        if user_id <= 0 or not isinstance(token, str) or not token:
            raise HholoveError("Login response lacks a usable user ID or token")
        if mainland:
            raise HholoveError("Login response belongs to a different account region")
        if self._user_id is not None and user_id != self._user_id:
            raise HholoveAuthError("The login returned a different HHOLOVE account")
        self._user_id, self._token = user_id, token
        return str(user_id)

    async def async_today(self, timezone: str) -> dict[str, LitterBoxData]:
        """Read today's feed."""
        data = await self._authenticated_post(
            _TODAY,
            timezone,
            {
                "zoneId": timezone,
                "userId": str(self._user_id),
                "requiredUserId": self._user_id,
            },
        )
        return _parse_devices(data)

    async def async_last_cleaned(
        self, device_uuid: str, day: date, timezone: ZoneInfo
    ) -> datetime | None:
        """Find this device's latest completed cleaning on the requested day."""
        day_string = day.isoformat()
        data = await self._authenticated_post(
            _DAY_DETAIL,
            timezone.key,
            {"uuid": device_uuid, "date": day_string, "zoneId": timezone.key},
        )
        if data.get("date") != day_string:
            raise HholoveError("Day history did not match the requested date")
        for device in _objects(data.get("deviceList")):
            if device.get("deviceUuid") == device_uuid:
                return _latest_cleaning(device, day, timezone)
        raise HholoveError("Day history omitted the requested device")

    async def _authenticated_post(
        self, path: str, timezone: str, body: dict[str, Any]
    ) -> dict[str, Any]:
        """Read activity and recover a rejected session once."""
        token = self._token
        if token is None:
            raise HholoveError("Sign in before reading history")
        try:
            return await self._post(path, timezone, token=token, body=body)
        except HholoveAuthError:
            pass

        async with self._refresh_lock:
            if token != self._token:
                return await self._post(path, timezone, token=self._token, body=body)
            try:
                await self._renew_token(timezone, token)
                return await self._post(path, timezone, token=self._token, body=body)
            except HholoveAuthError:
                if self._sign_in_again is None:
                    raise
            await self._sign_in_again(timezone)
            return await self._post(path, timezone, token=self._token, body=body)

    async def _renew_token(self, timezone: str, token: str) -> None:
        renewal = await self._post(_REFRESH, timezone, token=token)
        new_token = renewal.get("newToken")
        if (
            str(renewal.get("userId")) != str(self._user_id)
            or not isinstance(new_token, str)
            or not new_token
        ):
            raise HholoveAuthError(
                "Refresh response lacks a token for the signed-in account"
            )
        self._token = new_token


def _objects(items: Any) -> list[dict[str, Any]]:
    return (
        [item for item in items if isinstance(item, dict)]
        if isinstance(items, list)
        else []
    )


def _latest_cleaning(
    device: dict[str, Any], day: date, timezone: ZoneInfo
) -> datetime | None:
    latest = None
    for activity in _objects(device.get("catActList")):
        for record in _objects(activity.get("restroomDetail")):
            timestamp = record.get("timestamp")
            if (
                record.get("dpCode") != "clean"
                or record.get("dpValue") != "finish"
                or type(timestamp) is not int
                or timestamp <= 0
            ):
                continue
            try:
                completed = datetime.fromtimestamp(timestamp / 1000, UTC)
                if completed.astimezone(timezone).date() != day:
                    continue
            except (OverflowError, OSError, ValueError):
                continue
            if latest is None or completed > latest:
                latest = completed
    return latest


def _parse_devices(data: dict[str, Any]) -> dict[str, LitterBoxData]:
    devices = data.get("deviceList")
    if devices is None:
        return {}
    if not isinstance(devices, list):
        raise HholoveError("History response did not contain a device list")

    result: dict[str, LitterBoxData] = {}
    for device in _objects(devices):
        device_id = device.get("deviceId")
        if not (
            (isinstance(device_id, str) and device_id.strip())
            or (type(device_id) is int and device_id > 0)
        ):
            continue
        summary = device.get("summary")
        count = summary.get("totalToiletCount") if isinstance(summary, dict) else None
        status = device.get("deviceStatus")
        uuid = device.get("deviceUuid")
        result[str(device_id)] = LitterBoxData(
            visits=count if type(count) is int and count >= 0 else None,
            online=status == "online" if status in ("online", "offline") else None,
            uuid=uuid if isinstance(uuid, str) and uuid.strip() else None,
        )
    return result
