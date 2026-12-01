"""Lifecycle of a local ONVIF push subscription and HA webhook."""
import asyncio
from contextlib import suppress
from datetime import datetime, timezone
import ipaddress
import time

from aiohttp import web
from homeassistant.components import webhook
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.helpers.network import get_url, NoURLAvailableError
from yarl import URL

from .api import CameraError
from .const import DOMAIN
from .onvif import MotionState, OnvifPush, motion_events


class DvsMotion:
    def __init__(self, hass, entry, api):
        self.hass, self.entry, self.api = hass, entry, api
        self.state = MotionState()
        self.status = "starting"
        self.last_event = None
        self.listeners = set()
        self.client = None
        self.task = None
        self.hook_id = webhook.async_generate_id()
        self.registered = False
        self.stop_listener = None
        self.allowed_sources = set()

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
            if peer not in self.allowed_sources:
                return web.Response(status=403)
            body = bytearray()
            async for chunk in request.content.iter_chunked(4096):
                body.extend(chunk)
                if len(body) > 65536:
                    return web.Response(status=413)
            events = motion_events(bytes(body))
        except (CameraError, ValueError):
            return web.Response(status=400)
        if events:
            self.state.update(events)
            self.last_event = datetime.now(timezone.utc)
            self.status = "receiving"
            self.notify()
        return web.Response(status=200)

    async def start(self):
        """No failure in motion setup can disable the illumination entities."""
        self.task = self.hass.async_create_background_task(self.run(), f"DVS motion {self.entry.entry_id}")
        self.stop_listener = self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, self._on_stop)

    async def _on_stop(self, event):
        await self.stop()

    async def run(self):
        try:
            port = int(self.api.onvif.get("ov_port", "0"))
            if self.api.onvif.get("ov_enable") != "1" or not 1 <= port <= 65535:
                self.status = "onvif_disabled"
                self.notify()
                return
            self.client = OnvifPush(self.api.session, self.entry.data["host"], port,
                self.entry.data["username"], self.entry.data["password"],
                self.api.onvif.get("ov_authflag") == "1")
            while True:
                try:
                    if not self.registered:
                        base = self.entry.options.get("callback_url")
                        if not base:
                            base = get_url(self.hass, allow_external=False, allow_cloud=False, prefer_external=False)
                            # Old camera firmware often cannot resolve mDNS names.
                            if self.hass.config.api and URL(base).scheme == "http":
                                base = str(URL(base).with_host(self.hass.config.api.local_ip))
                        parsed = URL(base)
                        if parsed.scheme != "http" or not parsed.host or parsed.user or parsed.query_string or parsed.fragment:
                            raise ValueError("A local HTTP callback URL is required")
                        callback_url = str(parsed).rstrip("/") + webhook.async_generate_path(self.hook_id)
                        resolved = await asyncio.get_running_loop().getaddrinfo(self.entry.data["host"], port)
                        self.allowed_sources = {ipaddress.ip_address(item[4][0]) for item in resolved}
                        webhook.async_register(self.hass, DOMAIN, "DVS motion", self.hook_id,
                            self.handle, local_only=True, allowed_methods=["POST"])
                        self.registered = True
                    if self.client.subscription is None:
                        self.state = MotionState()
                        await self.client.discover()
                        await self.client.subscribe(callback_url)
                        self.status = "receiving" if self.state.value is not None else "waiting_for_event"
                    elif time.monotonic() >= self.client.renew_at:
                        await self.client.renew()
                    self.notify()
                    await asyncio.sleep(max(0.2, min(5, self.client.renew_at - time.monotonic())))
                except (CameraError, OSError, ValueError, NoURLAvailableError):
                    self.status = "connection_error"
                    self.state = MotionState()
                    await self.client.close()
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
        if self.stop_listener:
            self.stop_listener()
            self.stop_listener = None
        if self.task:
            task, self.task = self.task, None
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
