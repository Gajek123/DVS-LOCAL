"""Local JPEG and RTSP access, independent of ONVIF event availability."""
import asyncio
import time

import aiohttp
from yarl import URL

from .api import CameraError, CameraAuthError, parse_variables


class CameraMedia:
    def __init__(self, api, username, password):
        self.api = api
        self.username, self.password = username, password
        self.rtsp_port = None
        self.rtsp_auth = True
        self._lock = asyncio.Lock()
        self._image = None
        self._image_time = 0.0

    async def discover(self):
        try:
            values = parse_variables(await self.api._request([('cmd', 'getrtspport'), ('cmd', 'getrtspauth')]))
            port = int(values.get('rtspport', '0'))
            self.rtsp_port = port if 1 <= port <= 65535 else None
            self.rtsp_auth = values.get('rtsp_aenable') != '0'
        except (CameraError, ValueError):
            self.rtsp_port = None  # JPEG remains usable without RTSP discovery.

    def stream_url(self, profile):
        if profile not in ('main', 'sub', 'snapshot'):
            raise ValueError('Unknown stream profile')
        if profile == 'snapshot' or self.rtsp_port is None:
            return None
        url = URL.build(scheme='rtsp', host=self.api.base_url.host,
                        port=self.rtsp_port, path='/11' if profile == 'main' else '/12')
        if self.rtsp_auth and self.username:
            url = url.with_user(self.username).with_password(self.password)
        return str(url)

    async def snapshot(self):
        async with self._lock:
            if self._image is not None and time.monotonic() - self._image_time < 2:
                return self._image
            try:
                async with self.api.session.get(self.api.base_url / 'tmpfs/auto.jpg',
                        headers=self.api._headers, allow_redirects=False,
                        timeout=aiohttp.ClientTimeout(total=10)) as response:
                    if response.status in (401, 403):
                        raise CameraAuthError('Snapshot authentication rejected')
                    if response.status != 200:
                        raise CameraError('Snapshot HTTP error')
                    image = bytearray()
                    async for chunk in response.content.iter_chunked(65536):
                        image.extend(chunk)
                        if len(image) > 8 * 1024 * 1024:
                            raise CameraError('Snapshot exceeds size limit')
                    # Some OEM firmware pads its JPEG buffer with NUL bytes.
                    # Only discard that padding; incomplete images still fail.
                    image = image.rstrip(b'\x00')
                    if not image.startswith(b'\xff\xd8\xff') or not image.endswith(b'\xff\xd9'):
                        raise CameraError('Camera returned an invalid JPEG')
            except (aiohttp.ClientError, TimeoutError) as err:
                raise CameraError('Cannot fetch camera image') from err
            self._image = bytes(image)
            self._image_time = time.monotonic()
            return self._image
