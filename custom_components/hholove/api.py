"""Async client for the global HHOLOVE activity API."""

from asyncio import Lock
from dataclasses import dataclass
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout

_BASE_URL = "https://api.hhopla.com"
_LOGIN = "/user/v2/login_v2"
_REFRESH = "/user/v2/refreshToken"
_TODAY = "/restroom/enter/today/toiletForAllInOne"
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


class HholoveClient:
    """Read the daily feed using one in-memory account session."""

    def __init__(self, session: ClientSession) -> None:
        self._session = session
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
        self._user_id = self._token = None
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
        self._user_id, self._token = user_id, token
        return str(user_id)

    async def async_today(self, timezone: str) -> dict[str, LitterBoxData]:
        """Read today's feed, renewing and retrying once on HTTP 401."""
        token = self._token
        if token is None:
            raise HholoveError("Sign in before reading history")
        body = {
            "zoneId": timezone,
            "userId": str(self._user_id),
            "requiredUserId": self._user_id,
        }
        try:
            data = await self._post(_TODAY, timezone, token=token, body=body)
        except HholoveAuthError:
            async with self._refresh_lock:
                if token == self._token:
                    renewal = await self._post(_REFRESH, timezone, token=token)
                    new_token = renewal.get("newToken")
                    if (
                        str(renewal.get("userId")) != str(self._user_id)
                        or not isinstance(new_token, str)
                        or not new_token
                    ):
                        raise HholoveAuthError(
                            "Refresh response lacks a token for the signed-in account"
                        ) from None
                    self._token = new_token
                token = self._token
            data = await self._post(_TODAY, timezone, token=token, body=body)
        return _parse_devices(data)


def _parse_devices(data: dict[str, Any]) -> dict[str, LitterBoxData]:
    devices = data.get("deviceList")
    if devices is None:
        return {}
    if not isinstance(devices, list):
        raise HholoveError("History response did not contain a device list")

    result: dict[str, LitterBoxData] = {}
    for device in devices:
        if not isinstance(device, dict):
            continue
        device_id = device.get("deviceId")
        if not (
            (isinstance(device_id, str) and device_id.strip())
            or (type(device_id) is int and device_id > 0)
        ):
            continue
        summary = device.get("summary")
        count = summary.get("totalToiletCount") if isinstance(summary, dict) else None
        status = device.get("deviceStatus")
        result[str(device_id)] = LitterBoxData(
            visits=count if type(count) is int and count >= 0 else None,
            online=status == "online" if status in ("online", "offline") else None,
        )
    return result
