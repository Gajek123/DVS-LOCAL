"""Lifecycle of a local ONVIF push subscription and HA webhook."""
import asyncio
from contextlib import suppress
from datetime import datetime, timezone
import ipaddress
import logging
import secrets
import time

from aiohttp import web
from homeassistant.components import webhook
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.helpers.network import get_url, NoURLAvailableError
from yarl import URL

from .api import CameraError, CameraAuthError, parse_variables
from .const import DOMAIN
from .onvif import MotionState, OnvifPush, OnvifConnectionError, motion_events
from .motion_network import callback_base

_LOGGER = logging.getLogger(__name__)
MAX_CALLBACK_LENGTH = 50
DEFAULT_HOLD = 15
REPAIR_AFTER = 120


class CallbackTooLong(ValueError):
    """Camera firmware cannot handle long consumer addresses."""


class DvsMotion:
    def __init__(self, hass, entry, api):
        self.hass, self.entry, self.api = hass, entry, api
        self.state = MotionState()
        self.status = "starting"
        self.last_event = None
        self.listeners = set()
        self.client = None
        self.task = None
        # Tested DVS firmware (gSOAP) silently drops events for consumer URLs
        # longer than ~50 characters (path > ~25) and crashes its ONVIF
        # service at ~100 (HA's default 64-hex webhook id gives 102). A short
        # id keeps "/api/webhook/<id>" at 24 characters; the receiver only
        # accepts requests from the camera's own IP on the local network.
        self.hook_id = f"dvs{secrets.token_hex(4)}"
        self.registered = False
        self.stop_listener = None
        self.allowed_sources = set()
        self.error_code = None
        self.phase = "starting"
        self.port = None
        self.last_attempt = None
        self._last_warning = None
        self.notifications_received = 0
        self.notifications_ignored = 0
        self.notification_error = None
        self.synchronization = "not_requested"
        self.mode = None
        self.callback_url = None
        self._pullpoint_unsupported = False
        self._last_motion = None
        self._refused_since = None
        self._repair_shown = False
        self._hold_timer = None

    @property
    def active(self):
        return self.client is not None and self.client.subscription is not None and time.monotonic() < self.client.expires_at

    def add_listener(self, listener):
        self.listeners.add(listener)
        return lambda: self.listeners.discard(listener)

    def notify(self):
        for listener in tuple(self.listeners):
            listener()

    async def handle(self, hass, webhook_id, request):
        try:
            peer = ipaddress.ip_address(request.remote or "")
            if isinstance(peer, ipaddress.IPv6Address) and peer.ipv4_mapped:
                peer = peer.ipv4_mapped
            if peer not in self.allowed_sources:
                return web.Response(status=403)
            self.notifications_received += 1
            body = bytearray()
            async for chunk in request.content.iter_chunked(4096):
                body.extend(chunk)
                if len(body) > 65536:
                    return web.Response(status=413)
            events = motion_events(bytes(body))
        except (CameraError, ValueError):
            self.notification_error = "invalid_notification"
            self.notify()
            return web.Response(status=400)
        self.notification_error = None
        if events:
            self._apply(events, 0)
        else:
            self.notifications_ignored += 1
            self.notify()
        return web.Response(status=200)

    @property
    def hold(self):
        try:
            return max(0, int(self.entry.options.get("motion_hold", DEFAULT_HOLD)))
        except (AttributeError, TypeError, ValueError):
            return DEFAULT_HOLD

    @property
    def value(self):
        """Motion as shown in HA: raw camera state extended by the hold time.

        DVS cameras send IsMotion=true and ~1 s later false, repeating every
        few seconds while motion lasts; the hold keeps one continuous 'on'.
        """
        raw = self.state.value
        if raw is None or raw:
            return raw
        if self._last_motion is not None and time.monotonic() - self._last_motion < self.hold:
            return True
        return False

    def _apply(self, events, count):
        """Apply parsed motion events; count = extra messages from a pull."""
        if count:
            self.notifications_received += count
            self.notifications_ignored += max(0, count - len(events))
        if not events:
            return
        self.state.update(events)
        self.last_event = datetime.now(timezone.utc)
        self.status = "receiving"
        if self.state.value:
            self._last_motion = time.monotonic()
            if self._hold_timer:
                self._hold_timer.cancel()
                self._hold_timer = None
        elif self.state.value is False and self.value:
            if self._hold_timer:
                self._hold_timer.cancel()
            delay = self._last_motion + self.hold - time.monotonic()
            self._hold_timer = asyncio.get_running_loop().call_later(max(0, delay) + 0.05, self._hold_expired)
        self.notify()

    def _hold_expired(self):
        self._hold_timer = None
        self.notify()

    async def _ensure_webhook(self, port):
        """Register the push receiver only when push mode is actually used."""
        if self.registered:
            return self.callback_url
        self.phase = "callback_address"
        config = self.hass.config.api
        override = self.entry.options.get("callback_url")
        try:
            base = callback_base(override, getattr(config, 'local_ip', None),
                getattr(config, 'port', None), getattr(config, 'use_ssl', False))
        except ValueError:
            if override:
                raise
            base = callback_base(None, fallback=get_url(self.hass,
                allow_external=False, allow_cloud=False, prefer_external=False))
        self.callback_url = base + webhook.async_generate_path(self.hook_id)
        if len(self.callback_url) > MAX_CALLBACK_LENGTH:
            raise CallbackTooLong("Callback URL too long for camera firmware")
        self.phase = "resolve_camera"
        resolved = await asyncio.get_running_loop().getaddrinfo(self.entry.data["host"], port)
        self.allowed_sources = {ipaddress.ip_address(item[4][0]) for item in resolved}
        webhook.async_register(self.hass, DOMAIN, "DVS motion", self.hook_id,
            self.handle, local_only=True, allowed_methods=["POST"])
        self.registered = True
        return self.callback_url

    async def start(self):
        """No failure in motion setup can disable the illumination entities."""
        self.task = self.hass.async_create_background_task(self.run(), f"DVS motion {self.entry.entry_id}")
        self.stop_listener = self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, self._on_stop)

    def _repair(self, show):
        """Repairs entry when the camera's ONVIF service stays unreachable."""
        if show == self._repair_shown:
            return
        try:
            from homeassistant.helpers import issue_registry as ir
            issue_id = f"onvif_unreachable_{self.entry.entry_id}"
            if show:
                ir.async_create_issue(self.hass, DOMAIN, issue_id, is_fixable=False,
                    severity=ir.IssueSeverity.WARNING, translation_key="onvif_unreachable",
                    translation_placeholders={"name": self.entry.title, "port": str(self.port)})
            else:
                ir.async_delete_issue(self.hass, DOMAIN, issue_id)
        except (ImportError, AttributeError):
            return  # Outside HA (tests) there is no issue registry.
        self._repair_shown = show

    async def _on_stop(self, event):
        await self.stop()

    async def _wait_for_onvif(self):
        """ONVIF settings may be unreadable while the camera is booting, or
        ONVIF may be switched off in the camera. Keep checking instead of
        leaving motion permanently disabled until HA is restarted."""
        while True:
            if self.api.onvif.get("ov_enable") == "1":
                try:
                    port = int(self.entry.options.get("onvif_port", 0) or self.api.onvif.get("ov_port", "0"))
                except (TypeError, ValueError):
                    port = 0
                if 1 <= port <= 65535:
                    return port
                self.error_code = "invalid_onvif_port"
                self.status = "connection_error"
            elif self.api.onvif.get("ov_enable") is None:
                self.status, self.error_code = "connection_error", "onvif_settings_unavailable"
            else:
                self.status, self.error_code = "onvif_disabled", None
            self.phase = "configuration"
            self.notify()
            await asyncio.sleep(30 if self.error_code else 300)
            try:
                await self.api.read_onvif()
            except CameraError:
                pass

    async def run(self):
        try:
            port = await self._wait_for_onvif()
            self.port = port
            self.client = OnvifPush(self.api.session, self.entry.data["host"], port,
                self.entry.data["username"], self.entry.data["password"],
                self.api.onvif.get("ov_authflag") == "1")
            requested_mode = self.entry.options.get("motion_mode", "auto")
            while True:
                try:
                    self.last_attempt = datetime.now(timezone.utc)
                    if self.client.subscription is None:
                        self.state = MotionState()
                        self.phase = "discover_events"
                        await self.client.discover()
                        if requested_mode == "pullpoint" or (
                                requested_mode == "auto" and not self._pullpoint_unsupported):
                            self.phase = "subscribe_pullpoint"
                            try:
                                await self.client.create_pullpoint()
                            except (CameraAuthError, OnvifConnectionError):
                                raise
                            except CameraError:
                                # Firmware without PullPoint (some advertise it but
                                # answer ActionNotSupported): use push, don't retry.
                                if requested_mode == "pullpoint":
                                    raise
                                self._pullpoint_unsupported = True
                        if self.client.subscription is None:
                            callback_url = await self._ensure_webhook(port)
                            self.phase = "subscribe"
                            await self.client.subscribe(callback_url)
                        self.mode = self.client.mode
                        self.phase = "synchronize"
                        try:
                            await self.client.synchronize()
                            self.synchronization = "requested"
                        except (CameraAuthError, OnvifConnectionError):
                            raise
                        except CameraError:
                            # Older firmware can reject this optional operation.
                            # Keep the valid subscription and await real events.
                            self.synchronization = "failed"
                        self.status = "receiving" if self.state.value is not None else "waiting_for_event"
                        self.phase = "listening"
                        self.error_code = None
                        self._last_warning = None
                        self._refused_since = None
                        self._repair(False)
                        self.notify()
                    if time.monotonic() >= self.client.renew_at:
                        self.phase = "renew"
                        await self.client.renew()
                        self.phase = "listening"
                    if self.client.mode == "pullpoint":
                        self.phase = "pull"
                        started = time.monotonic()
                        events, count = await self.client.pull()
                        self.phase = "listening"
                        self._apply(events, count)
                        if not count and time.monotonic() - started < 1:
                            # Firmware that ignores the long-poll timeout must
                            # not be hammered with back-to-back requests.
                            await asyncio.sleep(1)
                    else:
                        self.notify()
                        await asyncio.sleep(max(0.2, min(5, self.client.renew_at - time.monotonic())))
                    if self.error_code is not None:
                        self.error_code = None
                        self._last_warning = None
                        self.notify()
                except (CameraError, OSError, ValueError, NoURLAvailableError) as err:
                    self.error_code = (err.code if isinstance(err, OnvifConnectionError) else
                        "authentication_failed" if isinstance(err, CameraAuthError) else
                        "callback_url_too_long" if isinstance(err, CallbackTooLong) else
                        "callback_address_missing" if self.phase == "callback_address" else
                        "protocol_error" if isinstance(err, CameraError) else "network_or_configuration_error")
                    self.status = "connection_error"
                    self.state = MotionState()
                    await self.client.close()
                    if self.error_code in ("connection_refused", "timeout"):
                        # DVS firmware: a dead ONVIF service only returns after
                        # a camera restart. Tell the user after 2 minutes.
                        self._refused_since = self._refused_since or time.monotonic()
                        if time.monotonic() - self._refused_since >= REPAIR_AFTER:
                            self._repair(True)
                    else:
                        self._refused_since = None
                    warning = (self.phase, self.error_code)
                    if warning != self._last_warning:
                        _LOGGER.warning("DVS motion: phase=%s, error=%s, ONVIF port=%s; retry in 30s",
                                        self.phase, self.error_code, self.port)
                        self._last_warning = warning
                    self.notify()
                    await asyncio.sleep(30)
                except Exception as err:
                    # Keep retrying after an unexpected runtime error; do not expose raw URLs.
                    self.error_code = "unexpected_error"
                    self.status = "connection_error"
                    self.state = MotionState()
                    await self.client.close()
                    warning = (self.phase, type(err).__name__)
                    if warning != self._last_warning:
                        _LOGGER.error("DVS motion stopped in phase %s (%s); retry in 30s", *warning)
                        self._last_warning = warning
                    self.notify()
                    await asyncio.sleep(30)
        finally:
            try:
                if self.client:
                    await self.client.close()
            finally:
                if self.registered:
                    webhook.async_unregister(self.hass, self.hook_id)
                    self.registered = False
                self.notify()

    async def stop(self):
        self._repair(False)
        if self._hold_timer:
            self._hold_timer.cancel()
            self._hold_timer = None
        if self.stop_listener:
            self.stop_listener()
            self.stop_listener = None
        if self.task:
            task, self.task = self.task, None
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
