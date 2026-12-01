"""Small, local-only client for the Hi3510 CGI used by tested DVS firmware."""
from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass
import ipaddress
import re

import aiohttp
from yarl import URL

from .const import INFRARED_MODES, LAMP_MODES


class CameraError(Exception):
    """Camera communication or protocol error."""


class CameraAuthError(CameraError):
    """Authentication rejected."""


class UnsupportedCamera(CameraError):
    """Camera does not expose the expected settings."""


def normalize_host(value: str) -> str:
    """Accept a host/IP, never a URL, path or embedded credentials."""
    host = value.strip().lower().rstrip(".")
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        if not host or len(host) > 253 or any(
            not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
            for part in host.split(".")
        ):
            raise ValueError("Enter an IP address or hostname") from None
        return host


def parse_variables(text: str) -> dict[str, str]:
    """Parse literal CGI assignments without executing camera JavaScript."""
    return dict(re.findall(
        r'\bvar\s+([a-zA-Z_]\w*)\s*=\s*["\x27]([^"\x27\r\n]*)["\x27]\s*;', text
    ))


@dataclass(frozen=True)
class CameraState:
    lamp_mode: str
    infrared_mode: str


class CameraApi:
    """HTTP Basic authentication, bounded requests and verified writes."""

    def __init__(self, session: aiohttp.ClientSession, host: str, port: int,
                 username: str, password: str) -> None:
        self.session = session
        self.base_url = URL.build(scheme="http", host=normalize_host(host), port=port)
        self.url = self.base_url / "web/cgi-bin/hi3510/param.cgi"
        if ":" in username:
            raise ValueError("Username cannot contain a colon")
        token = base64.b64encode(f"{username}:{password}".encode("latin-1")).decode("ascii")
        self._headers = {"Authorization": f"Basic {token}"} if username else {}
        self._lock = asyncio.Lock()

    async def _request(self, params: list[tuple[str, str]], *, write: bool = False) -> str:
        kwargs = {"data" if write else "params": params}
        try:
            async with self.session.request(
                "POST" if write else "GET", self.url, **kwargs, headers=self._headers,
                timeout=aiohttp.ClientTimeout(total=10), allow_redirects=False,
            ) as response:
                if response.status in (401, 403):
                    raise CameraAuthError("Authentication rejected")
                if response.status != 200:
                    raise CameraError(f"Camera returned HTTP {response.status}")
                body = bytearray()
                async for chunk in response.content.iter_chunked(4096):
                    body.extend(chunk)
                    if len(body) > 65536:
                        raise CameraError("Unexpectedly large response")
                text = body.decode("utf-8", errors="replace")
        except (aiohttp.ClientError, TimeoutError) as err:
            # Do not include URLs, authorization or raw responses in exceptions.
            raise CameraError("Cannot communicate with camera") from err
        if "username or password error" in text.lower():
            raise CameraAuthError("Authentication rejected")
        return text

    async def _read(self) -> CameraState:
        values = parse_variables(await self._request([
            ("cmd", "getlampattrex"), ("cmd", "getinfrared")
        ]))
        lamp = next((k for k, v in LAMP_MODES.items() if v == values.get("lamp_mode")), None)
        infrared = next((k for k, v in INFRARED_MODES.items() if v == values.get("infraredstat")), None)
        if lamp is None or infrared is None:
            raise UnsupportedCamera("Unsupported illumination response")
        return CameraState(lamp, infrared)

    async def read(self) -> CameraState:
        async with self._lock:
            return await self._read()

    async def set_mode(self, kind: str, option: str) -> CameraState:
        if kind not in ("lamp_mode", "infrared_mode"):
            raise ValueError("Invalid setting")
        modes = LAMP_MODES if kind == "lamp_mode" else INFRARED_MODES
        if option not in modes:
            raise ValueError("Invalid option")
        async with self._lock:
            if kind == "infrared_mode" and (await self._read()).lamp_mode != "normal":
                raise CameraError("Infrared control requires normal illumination mode")
            command, field = ("setlampattrex", "-lamp_mode") if kind == "lamp_mode" else ("setinfrared", "-infraredstat")
            result = await self._request([("cmd", command), (field, modes[option])], write=True)
            if "[succeed]" not in result.lower():
                raise CameraError("Camera did not confirm the write")
            for attempt in range(3):
                state = await self._read()
                if getattr(state, kind) == option:
                    return state
                if attempt < 2:
                    await asyncio.sleep(0.5)
            raise CameraError("Camera did not retain the requested setting")
