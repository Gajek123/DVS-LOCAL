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
    lamp_mode: str | None
    infrared_mode: str | None
    lamp_timeout: int | None = None
    ir_threshold: int | None = None
    model: str | None = None
    firmware: str | None = None
    hardware: str | None = None
    sd_status: str | None = None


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
        self.capabilities: set[str] = set()
        self.onvif: dict[str, str] = {}
        self._extra_commands: list[str] = []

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
        if ("lamp_mode" in values and lamp is None) or ("infraredstat" in values and infrared is None):
            raise UnsupportedCamera("Unknown illumination mode")
        if lamp is None and infrared is None:
            raise UnsupportedCamera("Unsupported illumination response")
        for command in self._extra_commands:
            try:
                values.update(parse_variables(await self._request([("cmd", command)])))
            except CameraAuthError:
                raise
            except CameraError:
                pass  # Optional diagnostics do not break illumination control.
        return CameraState(
            lamp, infrared, self._integer(values.get("lamp_timeout")),
            self._integer(values.get("saradc_switch_value")),
            values.get("model"), values.get("softVersion"),
            values.get("hardVersion"), values.get("sdstatus"),
        )

    @staticmethod
    def _integer(value: str | None) -> int | None:
        return int(value) if value is not None and value.isdecimal() else None

    async def discover(self) -> CameraState:
        """Read capabilities; never change camera settings during setup."""
        async with self._lock:
            for command, expected in (("getircutattr", "saradc_switch_value"), ("getserverinfo", "model")):
                try:
                    values = parse_variables(await self._request([("cmd", command)]))
                except CameraAuthError:
                    raise
                except CameraError:
                    continue
                if expected in values and command not in self._extra_commands:
                    self._extra_commands.append(command)
            try:
                values = parse_variables(await self._request([("cmd", "getonvifattr")]))
                self.onvif = {key: values[key] for key in ("ov_enable", "ov_port", "ov_authflag") if key in values}
            except CameraAuthError:
                raise
            except CameraError:
                self.onvif = {}
            state = await self._read()
            self.capabilities = {key for key in state.__dataclass_fields__ if getattr(state, key) is not None}
            return state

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
            if kind == "infrared_mode" and (await self._read()).lamp_mode not in (None, "normal"):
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

    async def set_number(self, kind: str, value: int) -> CameraState:
        """Write only a detected, bounded setting, then verify readback."""
        controls = {
            "lamp_timeout": ("setlampattrex", "-lamp_timeout", 5, 300),
            "ir_threshold": ("setircutattr", "-saradc_switch_value", 1, 1024),
        }
        if kind not in controls or kind not in self.capabilities:
            raise ValueError("Unsupported control")
        command, field, minimum, maximum = controls[kind]
        if isinstance(value, bool) or int(value) != value or not minimum <= value <= maximum:
            raise ValueError("Value outside supported range")
        async with self._lock:
            result = await self._request([("cmd", command), (field, str(int(value)))], write=True)
            if "[succeed]" not in result.lower():
                raise CameraError("Camera did not confirm the write")
            for attempt in range(3):
                state = await self._read()
                if getattr(state, kind) == value:
                    return state
                if attempt < 2:
                    await asyncio.sleep(0.5)
            raise CameraError("Camera did not retain the requested setting")
