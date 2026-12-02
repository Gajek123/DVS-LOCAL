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
    md_enabled: bool | None = None
    md_sensitivity: int | None = None
    detection_type: str | None = None


# Camera-side filtering of motion alarms ("Intelligent identification").
# "all" = plain motion detection; other values require the recognised object
# together with motion (camera "linkage trigger").
DETECTION_TYPES = {"all": None, "human": "0", "human_vehicle": "1",
                   "human_pet": "2", "human_vehicle_pet": "3"}
def is_ptz_model(model: str | None) -> bool:
    """Model codes encode the motor: ...N0Po... = fixed, ...N0Pm... = pan/tilt.

    Verified on C6F0SoZ3N0PoL2 (bullet) and C6F0SgZ0N0PmL2 (pan/tilt). Other
    letters are treated as motorised; the PTZ option can override detection.
    """
    match = re.search(r"N\dP([a-z])", model or "")
    return bool(match) and match.group(1) != "o"


PTZ_STEP_ACTIONS = ("up", "down", "left", "right", "zoomin", "zoomout", "focusin", "focusout")
PTZ_ACTIONS = PTZ_STEP_ACTIONS + ("stop", "home", "hscan", "vscan")
PTZ_PRESETS = 16
MD_FIELDS = ("name", "x", "y", "w", "h", "s", "t", "enable", "chn")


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
        self.onvif_unreadable = False
        self._extra_commands: list[str] = []
        self.ptz_url = self.base_url / "web/cgi-bin/hi3510/ptzctrl.cgi"
        self.motor: dict[str, str] = {}

    async def _request(self, params: list[tuple[str, str]], *, write: bool = False, url: URL | None = None) -> str:
        kwargs = {"data" if write else "params": params}
        try:
            async with self.session.request(
                "POST" if write else "GET", url or self.url, **kwargs, headers=self._headers,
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
                values.update(parse_variables(await self._request(self._params(command))))
            except CameraAuthError:
                raise
            except CameraError:
                pass  # Optional diagnostics do not break illumination control.
        sensitivity = self._integer(values.get("m1_sensitivity"))
        return CameraState(
            lamp, infrared, self._integer(values.get("lamp_timeout")),
            self._integer(values.get("saradc_switch_value")),
            values.get("model"), values.get("softVersion"),
            values.get("hardVersion"), values.get("sdstatus"),
            {"1": True, "0": False}.get(values.get("m1_enable")),
            sensitivity if sensitivity is not None and 1 <= sensitivity <= 100 else None,
            self._detection_type(values),
        )

    @staticmethod
    def _params(command):
        return [("cmd", command)] if isinstance(command, str) else list(command)

    @staticmethod
    def _detection_type(values):
        if "smd_enable" not in values:
            return None
        if values["smd_enable"] != "1" or values.get("md_alarm_type") != "on":
            # Without the linkage trigger every motion raises the alarm.
            return "all"
        return next((k for k, v in DETECTION_TYPES.items() if v == values.get("smd_type")), None)

    @staticmethod
    def _integer(value: str | None) -> int | None:
        return int(value) if value is not None and value.isdecimal() else None

    async def discover(self) -> CameraState:
        """Read capabilities; never change camera settings during setup."""
        async with self._lock:
            for command, expected in (
                ("getircutattr", "saradc_switch_value"), ("getserverinfo", "model"),
                ("getmdattr", "m1_enable"), ("getsmdattr", "smd_enable"), ("getsmdex", "smd_type"),
                ((("cmd", "getmdalarm"), ("-aname", "type")), "md_alarm_type"),
            ):
                try:
                    values = parse_variables(await self._request(self._params(command)))
                except CameraAuthError:
                    raise
                except CameraError:
                    continue
                if expected in values and command not in self._extra_commands:
                    self._extra_commands.append(command)
            try:
                await self._read_onvif()
                self.onvif_unreadable = False
            except CameraAuthError:
                raise
            except CameraError:
                self.onvif = {}
                self.onvif_unreadable = True  # e.g. camera still booting
            # Motor settings are informative only: fixed (bullet) cameras with
            # the same firmware also answer getmotorattr. Never move the camera here.
            try:
                self.motor = parse_variables(await self._request([("cmd", "getmotorattr")]))
            except CameraAuthError:
                raise
            except CameraError:
                self.motor = {}
            state = await self._read()
            self.capabilities = {key for key in state.__dataclass_fields__ if getattr(state, key) is not None}
            if is_ptz_model(state.model):
                self.capabilities.add("ptz")
            return state

    async def _read_onvif(self):
        values = parse_variables(await self._request([("cmd", "getonvifattr")]))
        self.onvif = {key: values[key] for key in ("ov_enable", "ov_port", "ov_authflag") if key in values}
        return self.onvif

    async def read_onvif(self) -> dict[str, str]:
        async with self._lock:
            return await self._read_onvif()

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

    async def _write(self, params):
        result = await self._request(params, write=True)
        if "[succeed]" not in result.lower():
            raise CameraError("Camera did not confirm the write")

    async def _verify(self, kind, expected):
        for attempt in range(3):
            state = await self._read()
            if getattr(state, kind) == expected:
                return state
            if attempt < 2:
                await asyncio.sleep(0.5)
        raise CameraError("Camera did not retain the requested setting")

    async def set_motion_detection(self, *, enabled: bool | None = None,
                                   sensitivity: int | None = None) -> CameraState:
        """Change region 1 of camera motion detection, keeping its area."""
        if "md_enabled" not in self.capabilities:
            raise ValueError("Unsupported control")
        if sensitivity is not None and (isinstance(sensitivity, bool) or int(sensitivity) != sensitivity
                                        or not 1 <= sensitivity <= 100):
            raise ValueError("Value outside supported range")
        if enabled is not None and not isinstance(enabled, bool):
            raise ValueError("Invalid setting")
        async with self._lock:
            current = parse_variables(await self._request([("cmd", "getmdattr")]))
            region = {field: current.get(f"m1_{key}") for field, key in (
                ("x", "x"), ("y", "y"), ("w", "w"), ("h", "h"), ("s", "sensitivity"),
                ("t", "threshold"), ("enable", "enable"))}
            if any(value is None or not value.isdecimal() for value in region.values()):
                raise UnsupportedCamera("Unexpected motion detection response")
            region.update(name="1", chn="1")
            if enabled is not None:
                region["enable"] = "1" if enabled else "0"
            if sensitivity is not None:
                region["s"] = str(int(sensitivity))
            if region["enable"] == current.get("m1_enable") and region["s"] == current.get("m1_sensitivity"):
                return await self._read()  # nothing to change; avoid a camera restart
            await self._write([("cmd", "setmdattr")] + [(f"-{key}", region[key]) for key in MD_FIELDS])
            if enabled is not None:
                state = await self._verify("md_enabled", enabled)
            if sensitivity is not None:
                state = await self._verify("md_sensitivity", int(sensitivity))
            return state

    async def set_detection_type(self, option: str) -> CameraState:
        """Camera-side object filter: plain motion or human/vehicle/pet."""
        if "detection_type" not in self.capabilities:
            raise ValueError("Unsupported control")
        if option not in DETECTION_TYPES:
            raise ValueError("Invalid option")
        async with self._lock:
            # The tested camera restarts after detection changes, so only
            # settings that actually differ are written.
            current = {}
            for command in ("getsmdattr", "getsmdex"):
                current.update(parse_variables(await self._request([("cmd", command)])))
            current.update(parse_variables(await self._request(
                [("cmd", "getmdalarm"), ("-aname", "type")])))
            enable, alarm = ("0", "off") if option == "all" else ("1", "on")
            if current.get("smd_enable") != enable:
                await self._write([("cmd", "setsmdattr"), ("-smd_enable", enable)])
            if option != "all" and current.get("smd_type") != DETECTION_TYPES[option]:
                # Same fields as the camera's own page; keep rect and threshold.
                await self._write([("cmd", "setsmdex"),
                                   ("-smd_rect", current.get("smd_rect", "1")),
                                   ("-smd_gthresh", current.get("smd_gthresh", "50")),
                                   ("-smd_type", DETECTION_TYPES[option])])
            if current.get("md_alarm_type") != alarm:
                await self._write([("cmd", "setmdalarm"), ("-aname", "type"), ("-switch", alarm)])
            return await self._verify("detection_type", option)

    @staticmethod
    def _check_ptz_reply(text):
        if "[error]" in text.lower() or "invalid" in text.lower():
            raise CameraError("Camera rejected the PTZ command")

    async def ptz(self, action: str, speed: int = 45) -> None:
        """Send one PTZ command exactly like the camera's own page."""
        if action not in PTZ_ACTIONS:
            raise ValueError("Invalid PTZ action")
        if isinstance(speed, bool) or int(speed) != speed or not 1 <= speed <= 63:
            raise ValueError("Speed outside supported range")
        async with self._lock:
            self._check_ptz_reply(await self._request(
                [("-step", "0"), ("-act", action), ("-speed", str(int(speed)))], url=self.ptz_url))

    async def ptz_step(self, action: str, speed: int, seconds: float) -> None:
        """Move for a bounded time, then always send stop."""
        if action not in PTZ_STEP_ACTIONS:
            raise ValueError("Invalid PTZ action")
        if not 0.1 <= seconds <= 10:
            raise ValueError("Step outside supported range")
        await self.ptz(action, speed)
        try:
            await asyncio.sleep(seconds)
        finally:
            await self.ptz("stop", speed)

    async def preset(self, action: str, number: int) -> None:
        """goto / save / delete a preset; numbers are 1-based as in the camera page."""
        if action not in ("goto", "save", "delete"):
            raise ValueError("Invalid preset action")
        if isinstance(number, bool) or int(number) != number or not 1 <= number <= PTZ_PRESETS:
            raise ValueError("Preset outside supported range")
        act, status = {"goto": ("goto", "1"), "save": ("set", "1"), "delete": ("set", "0")}[action]
        async with self._lock:
            self._check_ptz_reply(await self._request(
                [("cmd", "preset"), ("-act", act), ("-status", status), ("-number", str(int(number) - 1))]))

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
