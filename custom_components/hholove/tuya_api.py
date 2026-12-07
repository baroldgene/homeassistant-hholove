"""Tuya Smart Control and optional Developer Platform history."""

import hmac
import json
import re
from collections.abc import AsyncIterator
from hashlib import sha256
from time import monotonic, time_ns
from urllib.parse import urlencode

from aiohttp import ClientError, ClientSession, ClientTimeout, WSMsgType
from yarl import URL

REGIONS = {
    "AY": ("openapi.tuyacn.com", "wsmsgs.tuyacn.com"),
    "AZ": ("openapi.tuyaus.com", "wsmsgs.iot-wus.com"),
    "EU": ("openapi.tuyaeu.com", "wsmsgs.iot-eu.com"),
    "IN": ("openapi.tuyain.com", "wsmsgs.iot-ap.com"),
    "UE": ("openapi-ueaz.tuyaus.com", "wsmsgs.iot-eus.com"),
    "WE": ("openapi-weaz.tuyaeu.com", "wsmsgs.iot-weu.com"),
    "SG": ("openapi-sg.iotbing.com", "wsmsgs.iot-sea.com"),
}
TIMEOUT = ClientTimeout(total=10)


class TuyaError(Exception):
    """A sanitized Tuya request failure."""


class TuyaAuthError(TuyaError):
    """Tuya rejected the credentials."""


async def _request(
    session: ClientSession,
    method: str,
    url: URL,
    headers: dict,
    body: dict | None = None,
) -> dict:
    try:
        async with session.request(
            method,
            url,
            headers=headers,
            json=body,
            timeout=TIMEOUT,
            allow_redirects=False,
        ) as response:
            if response.status in (401, 403):
                raise TuyaAuthError("Tuya authorization failed")
            if response.status != 200:
                raise TuyaError(f"Tuya returned HTTP {response.status}")
            data = await response.json(content_type=None)
    except (ClientError, TimeoutError, ValueError):
        raise TuyaError("Could not read a Tuya response") from None
    if not isinstance(data, dict):
        raise TuyaError("Tuya returned an invalid response")
    if data.get("success") is not True:
        code = str(data.get("code", ""))
        if code in {"1004", "1010", "1011", "1012", "10010"}:
            raise TuyaAuthError(f"Tuya authorization failed ({code})")
        if code.isascii() and code.isdecimal() and len(code) <= 10:
            raise TuyaError(f"Tuya rejected the request ({code})")
        raise TuyaError("Tuya rejected the request")
    return data


class SmartControl:
    """Use the owner's Smart Control key for snapshots, commands and push."""

    def __init__(self, session: ClientSession, key: str, device_id: str) -> None:
        if (
            not re.fullmatch(r"sk-[A-Z]{2}[A-Za-z0-9_-]+", key)
            or key[3:5] not in REGIONS
        ):
            raise TuyaAuthError("Invalid Smart Control key")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", device_id):
            raise TuyaError("Invalid Tuya device ID")
        self.session = session
        self.key = key
        self.device_id = device_id
        self.host, self.ws_host = REGIONS[key[3:5]]
        self._device_url = f"https://{self.host}/v1.0/end-user/devices/{device_id}"

    async def snapshot(self) -> dict:
        response = await _request(
            self.session,
            "GET",
            URL(f"{self._device_url}/detail"),
            {"Authorization": f"Bearer {self.key}"},
        )
        result = response.get("result")
        if (
            not isinstance(result, dict)
            or result.get("device_id") != self.device_id
            or type(result.get("online")) is not bool
        ):
            raise TuyaError("Tuya did not return the selected device")
        properties = result.get("properties")
        if properties is None and not result["online"]:
            properties = {}
        if not isinstance(properties, dict):
            raise TuyaError("Tuya did not return device properties")
        return {
            **properties,
            "online": result["online"],
            "firmware": result.get("firmware_version"),
        }

    async def command(self, code: str, value: bool | int) -> None:
        await _request(
            self.session,
            "POST",
            URL(f"{self._device_url}/shadow/properties/issue"),
            {"Authorization": f"Bearer {self.key}"},
            {"properties": json.dumps({code: value})},
        )

    async def events(self) -> AsyncIterator[dict | None]:
        """Yield None on a successful subscription, then filtered device events."""
        async with self.session.ws_connect(
            f"wss://{self.ws_host}",
            headers={"Authorization": self.key},
            heartbeat=30,
            max_msg_size=256 * 1024,
        ) as socket:
            yield None
            async for message in socket:
                if message.type is not WSMsgType.TEXT:
                    continue
                try:
                    event = json.loads(message.data)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                data = event.get("data")
                if isinstance(data, dict) and data.get("devId") == self.device_id:
                    yield event


class ProjectHistory:
    """Read timestamped reports using a linked Tuya Cloud project."""

    def __init__(
        self,
        session: ClientSession,
        device_id: str,
        client_id: str,
        secret: str,
        region: str,
    ) -> None:
        self.session = session
        self.device_id = device_id
        self.client_id = client_id
        self.secret = secret.encode()
        self.host = REGIONS[region][0]
        self.token = ""
        self.expires = 0.0

    async def _get(self, path: str, *, authenticated: bool) -> dict:
        timestamp = str(time_ns() // 1_000_000)
        token = self.token if authenticated else ""
        to_sign = f"{self.client_id}{token}{timestamp}GET\n{sha256(b'').hexdigest()}\n\n{path}"
        headers = {
            "client_id": self.client_id,
            "t": timestamp,
            "sign_method": "HMAC-SHA256",
            "sign": hmac.digest(self.secret, to_sign.encode(), "sha256").hex().upper(),
        }
        if authenticated:
            headers["access_token"] = token
        return await _request(
            self.session,
            "GET",
            URL(f"https://{self.host}{path}", encoded=True),
            headers,
        )

    async def _authenticate(self) -> None:
        data = (await self._get("/v1.0/token?grant_type=1", authenticated=False)).get(
            "result"
        )
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("access_token"), str)
            or type(data.get("expire_time")) is not int
            or data["expire_time"] <= 0
        ):
            raise TuyaAuthError("Tuya project did not issue a token")
        self.token = data["access_token"]
        self.expires = monotonic() + max(0, data["expire_time"] - 30)

    async def reports(self, start: int, end: int) -> list[dict]:
        """Read every page before advancing the history cursor."""
        if monotonic() >= self.expires:
            await self._authenticate()
        path = f"/v2.0/cloud/thing/{self.device_id}/report-logs"
        reports = []
        cursor = ""
        for _ in range(30):
            params = {
                "codes": "cat_toileting_record,completion_of_cleaning",
                "end_time": end,
                "last_row_key": cursor,
                "size": 100,
                "start_time": start,
            }
            query = urlencode(params, safe=",")
            try:
                response = await self._get(f"{path}?{query}", authenticated=True)
            except TuyaAuthError:
                await self._authenticate()
                response = await self._get(f"{path}?{query}", authenticated=True)
            result = response.get("result")
            if (
                not isinstance(result, dict)
                or result.get("device_id") != self.device_id
                or not isinstance(result.get("logs"), list)
                or type(result.get("has_more")) is not bool
            ):
                raise TuyaError("Tuya did not return history for the selected device")
            reports.extend(row for row in result["logs"] if isinstance(row, dict))
            if not result["has_more"]:
                return reports
            next_cursor = result.get("last_row_key")
            if (
                not isinstance(next_cursor, str)
                or not next_cursor
                or next_cursor == cursor
            ):
                raise TuyaError("Tuya history pagination failed")
            cursor = next_cursor
        raise TuyaError("Tuya returned too many history pages")
