"""Minimal ONVIF push event client for DVS; no vendor JavaScript execution."""
from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import os
import time
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

import aiohttp
from yarl import URL

from .api import CameraError, CameraAuthError


class OnvifConnectionError(CameraError):
    """Safe error code without a URL or credential-bearing response."""
    def __init__(self, code):
        self.code = code
        super().__init__(code)

SOAP = "http://www.w3.org/2003/05/soap-envelope"
WSA = "http://www.w3.org/2005/08/addressing"
WSNT = "http://docs.oasis-open.org/wsn/b-2"
TT = "http://www.onvif.org/ver10/schema"
TEV = "http://www.onvif.org/ver10/events/wsdl"
TDS = "http://www.onvif.org/ver10/device/wsdl"
WSSE = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
WSU = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd"
TOKEN = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0"
BASE64 = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary"


def parse_xml(data: bytes):
    if len(data) > 65536 or b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
        raise CameraError("Unsafe or oversized ONVIF response")
    try:
        # UTF-8 decoding also rejects UTF-16 DTD bypasses.
        return ET.fromstring(data.decode("utf-8"))
    except (ET.ParseError, UnicodeDecodeError) as err:
        raise CameraError("Invalid ONVIF XML") from err


MOTION_TOPICS = (
    "RuleEngine/CellMotionDetector/Motion",
    "RuleEngine/MotionRegionDetector/Motion",
    "VideoSource/MotionAlarm",
)


def _local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def motion_events(data):
    """Return explicit motion booleans only, never infer false from an empty body.

    Accepts raw bytes (push notification) or an already parsed root
    (PullMessages response).
    """
    root = parse_xml(data) if isinstance(data, (bytes, bytearray)) else data
    events = []
    for notification in root.iter(f"{{{WSNT}}}NotificationMessage"):
        topic = notification.findtext(f"{{{WSNT}}}Topic", "")
        topic = "/".join(part.split(":")[-1] for part in topic.strip().split("/"))
        if topic not in MOTION_TOPICS:
            continue
        for message in notification.iter(f"{{{TT}}}Message"):
            source = message.find(f"{{{TT}}}Source")
            key = (topic, tuple(sorted((item.get("Name", ""), item.get("Value", ""))
                   for item in (source if source is not None else []))))
            payload = message.find(f"{{{TT}}}Data")
            for item in (payload if payload is not None else []):
                if item.get("Name") not in ("IsMotion", "State"):
                    continue
                raw = item.get("Value", "").lower()
                if raw not in ("true", "false", "1", "0"):
                    continue
                timestamp = message.get("UtcTime")
                try:
                    stamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00")) if timestamp else None
                    if stamp is not None and stamp.tzinfo is None:
                        stamp = None
                except ValueError:
                    stamp = None
                deleted = message.get("PropertyOperation") == "Deleted"
                events.append((key, None if deleted else raw in ("true", "1"), stamp))
    return events


class MotionState:
    """Aggregate independent motion regions and discard stale notifications."""
    def __init__(self):
        self.sources = {}
        self.timestamps = {}

    @property
    def value(self):
        return any(self.sources.values()) if self.sources else None

    def update(self, events):
        for key, value, stamp in events:
            previous = self.timestamps.get(key)
            if stamp is not None and previous is not None and stamp < previous:
                continue
            if stamp is not None:
                self.timestamps[key] = stamp
            if value is None:
                self.sources.pop(key, None)
            else:
                self.sources[key] = value


class OnvifPush:
    """ONVIF event client: PullPoint (preferred) or WS-BaseNotification push."""
    def __init__(self, session, host, port, username, password, auth_required=False):
        self.session = session
        self.origin = URL.build(scheme="http", host=host, port=port)
        self.event_url = self.origin / "onvif/event_service"
        self.subscription = None
        self.mode = None
        self.references = ""
        self.username, self.password = username, password
        self.auth_required = auth_required
        self.renew_at = 0.0
        self.expires_at = 0.0
        self.clock_offset = 0.0

    def _endpoint(self, address):
        url = URL(address)
        if url.scheme != "http" or url.port != self.origin.port or url.user is not None or not url.path.startswith("/onvif/"):
            raise CameraError("Unexpected ONVIF endpoint")
        # Never send credentials to a host supplied by the camera.
        return url.with_host(self.origin.host).with_fragment(None)

    def _security(self):
        if not self.auth_required:
            return ""
        nonce = os.urandom(20)
        # Use the camera clock: PasswordDigest is rejected when Created is skewed.
        created = datetime.fromtimestamp(time.time() + self.clock_offset, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        digest = base64.b64encode(hashlib.sha1(nonce + created.encode() + self.password.encode()).digest()).decode()
        return (f'<wsse:Security s:mustUnderstand="1"><wsse:UsernameToken>'
                f'<wsse:Username>{escape(self.username)}</wsse:Username>'
                f'<wsse:Password Type="{TOKEN}#PasswordDigest">{digest}</wsse:Password>'
                f'<wsse:Nonce EncodingType="{BASE64}">{base64.b64encode(nonce).decode()}</wsse:Nonce>'
                f'<wsu:Created>{created}</wsu:Created></wsse:UsernameToken></wsse:Security>')

    async def soap(self, url, body, action, references="", *, timeout=10, secure=True):
        envelope = (f'<s:Envelope xmlns:s="{SOAP}" xmlns:wsa="{WSA}" xmlns:wsnt="{WSNT}" '
                    f'xmlns:tev="{TEV}" xmlns:tds="{TDS}" xmlns:wsse="{WSSE}" xmlns:wsu="{WSU}">'
                    f'<s:Header><wsa:Action>{escape(action)}</wsa:Action><wsa:To>{escape(str(url))}</wsa:To>'
                    f'{self._security() if secure else ""}{references}</s:Header><s:Body>{body}</s:Body></s:Envelope>')
        try:
            async with self.session.post(url, data=envelope.encode(),
                    headers={"Content-Type": f'application/soap+xml; charset=utf-8; action="{action}"'},
                    timeout=aiohttp.ClientTimeout(total=timeout), allow_redirects=False) as response:
                if response.status in (401, 403):
                    raise CameraAuthError("ONVIF authentication rejected")
                data = bytearray()
                async for chunk in response.content.iter_chunked(4096):
                    data.extend(chunk)
                    if len(data) > 65536:
                        raise CameraError("Oversized ONVIF response")
                root = parse_xml(bytes(data))
                if root.find(f".//{{{SOAP}}}Fault") is not None:
                    raise CameraError("ONVIF operation rejected")
                if response.status != 200:
                    raise CameraError("ONVIF HTTP error")
                return root
        except aiohttp.ClientConnectorError as err:
            refused = isinstance(err.os_error, ConnectionRefusedError)
            raise OnvifConnectionError("connection_refused" if refused else "network_error") from err
        except TimeoutError as err:
            raise OnvifConnectionError("timeout") from err
        except aiohttp.ClientError as err:
            raise OnvifConnectionError("network_error") from err

    async def sync_clock(self):
        """Read camera UTC time (unauthenticated per ONVIF) to avoid digest skew."""
        try:
            root = await self.soap(self.origin / "onvif/device_service",
                '<tds:GetSystemDateAndTime/>', f"{TDS}/GetSystemDateAndTime", secure=False)
        except CameraAuthError:
            return
        except OnvifConnectionError:
            raise
        except CameraError:
            return
        utc = root.find(f".//{{{TT}}}UTCDateTime")
        if utc is None:
            return
        try:
            parts = [int(utc.findtext(f".//{{{TT}}}{name}")) for name in
                     ("Year", "Month", "Day", "Hour", "Minute", "Second")]
            camera = datetime(*parts, tzinfo=timezone.utc).timestamp()
        except (TypeError, ValueError):
            return
        offset = camera - time.time()
        self.clock_offset = offset if abs(offset) > 5 else 0.0

    async def discover(self):
        await self.sync_clock()
        root = await self.soap(self.origin / "onvif/device_service",
            '<tds:GetCapabilities><tds:Category>Events</tds:Category></tds:GetCapabilities>',
            f"{TDS}/GetCapabilities")
        address = root.findtext(f".//{{{TT}}}Events/{{{TT}}}XAddr")
        if not address:
            raise CameraError("Camera does not advertise ONVIF events")
        self.event_url = self._endpoint(address)
        root = await self.soap(self.event_url, '<tev:GetEventProperties/>',
                              f"{TEV}/EventPortType/GetEventPropertiesRequest")
        if not any(item.get("Name") == "IsMotion" or
                   _local(item.tag) in ("MotionAlarm", "CellMotionDetector", "MotionRegionDetector")
                   for item in root.iter()):
            raise CameraError("No supported motion topic advertised")

    @staticmethod
    def _lifetime(root):
        current = expiry = None
        for item in root.iter():
            name = _local(item.tag)
            if name == "CurrentTime" and current is None:
                current = (item.text or "").strip()
            elif name == "TerminationTime" and expiry is None:
                expiry = (item.text or "").strip()
        try:
            lifetime = (datetime.fromisoformat(expiry.replace("Z", "+00:00")) -
                        datetime.fromisoformat(current.replace("Z", "+00:00"))).total_seconds()
            if lifetime <= 0:
                raise ValueError
        except (TypeError, AttributeError, ValueError):
            return None
        return lifetime

    def _lease(self, root):
        lifetime = self._lifetime(root)
        if lifetime is None:
            raise CameraError("Invalid ONVIF subscription lifetime")
        now = time.monotonic()
        self.expires_at = now + lifetime
        self.renew_at = now + min(30, lifetime / 2)

    async def create_pullpoint(self):
        """Camera-side event queue polled by HA; needs no callback address."""
        root = await self.soap(self.event_url,
            '<tev:CreatePullPointSubscription><tev:InitialTerminationTime>PT60S</tev:InitialTerminationTime>'
            '</tev:CreatePullPointSubscription>',
            f"{TEV}/EventPortType/CreatePullPointSubscriptionRequest")
        address = None
        for item in root.iter():
            if _local(item.tag) == "SubscriptionReference":
                address = item.findtext(f"{{{WSA}}}Address")
                parameters = item.find(f"{{{WSA}}}ReferenceParameters")
                break
        if not address:
            raise CameraError("Missing ONVIF PullPoint subscription")
        subscription = self._endpoint(address)
        self.references = "".join(ET.tostring(child, encoding="unicode") for child in parameters) if parameters is not None else ""
        self._lease(root)
        self.subscription, self.mode = subscription, "pullpoint"

    async def pull(self, wait=5, limit=32):
        """Long-poll PullMessages; returns (motion events, notification count)."""
        root = await self.soap(self.subscription,
            f'<tev:PullMessages><tev:Timeout>PT{int(wait)}S</tev:Timeout>'
            f'<tev:MessageLimit>{int(limit)}</tev:MessageLimit></tev:PullMessages>',
            f"{TEV}/PullPointSubscription/PullMessagesRequest", self.references, timeout=wait + 10)
        lifetime = self._lifetime(root)
        if lifetime is not None:
            # Many cameras extend the lease on every pull; never shorten renew_at.
            self.expires_at = max(self.expires_at, time.monotonic() + lifetime)
        count = sum(1 for _ in root.iter(f"{{{WSNT}}}NotificationMessage"))
        return motion_events(root), count

    async def subscribe(self, callback_url):
        root = await self.soap(self.event_url,
            f'<wsnt:Subscribe><wsnt:ConsumerReference><wsa:Address>{escape(callback_url)}</wsa:Address>'
            '</wsnt:ConsumerReference><wsnt:InitialTerminationTime>PT60S</wsnt:InitialTerminationTime></wsnt:Subscribe>',
            'http://docs.oasis-open.org/wsn/bw-2/NotificationProducer/SubscribeRequest')
        address = root.findtext(f".//{{{WSNT}}}SubscriptionReference/{{{WSA}}}Address")
        if not address:
            raise CameraError("Missing ONVIF subscription")
        subscription = self._endpoint(address)
        parameters = root.find(f".//{{{WSA}}}ReferenceParameters")
        self.references = "".join(ET.tostring(child, encoding="unicode") for child in parameters) if parameters is not None else ""
        self._lease(root)
        self.subscription, self.mode = subscription, "push"

    async def renew(self):
        try:
            root = await self.soap(self.subscription,
                '<wsnt:Renew><wsnt:TerminationTime>PT60S</wsnt:TerminationTime></wsnt:Renew>',
                'http://docs.oasis-open.org/wsn/bw-2/SubscriptionManager/RenewRequest', self.references)
        except (CameraAuthError, OnvifConnectionError):
            raise
        except CameraError:
            # Some PullPoint implementations reject Renew but extend the lease on
            # every PullMessages. Keep the subscription while that lease is valid.
            if self.mode == "pullpoint" and self.expires_at - time.monotonic() > 15:
                self.renew_at = time.monotonic() + 30
                return
            raise
        self._lease(root)

    async def synchronize(self):
        """Ask the producer to publish its current property states."""
        await self.soap(self.subscription, '<tev:SetSynchronizationPoint/>',
            f'{TEV}/PullPointSubscription/SetSynchronizationPointRequest', self.references)

    async def close(self):
        subscription, self.subscription = self.subscription, None
        self.mode = None
        self.expires_at = 0
        if subscription is not None:
            try:
                await self.soap(subscription, '<wsnt:Unsubscribe/>',
                    'http://docs.oasis-open.org/wsn/bw-2/SubscriptionManager/UnsubscribeRequest', self.references)
            except CameraError:
                pass  # Subscription has a bounded server-side lifetime.
