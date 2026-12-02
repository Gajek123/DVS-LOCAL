from contextlib import asynccontextmanager
import time

import aiohttp
from aiohttp import web
import pytest

from dvs_client.api import CameraApi, CameraError, CameraAuthError
from dvs_client.media import CameraMedia
from dvs_client.motion_network import callback_base

JPEG = b'\xff\xd8\xff\xe0test\xff\xd9'


@asynccontextmanager
async def media_server(body=JPEG, status=200):
    requests = []
    async def handle(request):
        requests.append(request.path)
        assert request.headers['Authorization'] == 'Basic dGVzdDpmaXh0dXJl'
        if request.path.endswith('param.cgi'):
            return web.Response(text='var rtspport="8554"; var rtsp_aenable="1";')
        return web.Response(body=body, status=status, content_type='image/jpeg')
    app = web.Application()
    app.router.add_get('/tmpfs/auto.jpg', handle)
    app.router.add_get('/web/cgi-bin/hi3510/param.cgi', handle)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, '127.0.0.1', 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        async with aiohttp.ClientSession() as session:
            yield CameraMedia(CameraApi(session, '127.0.0.1', port, 'test', 'fixture'), 'test', 'fixture'), requests
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_snapshot_cache_and_rtsp_discovery():
    async with media_server() as (media, requests):
        await media.discover()
        assert await media.snapshot() == JPEG
        assert await media.snapshot() == JPEG
        assert requests.count('/tmpfs/auto.jpg') == 1
        media._image_time = time.monotonic() - 3
        assert await media.snapshot() == JPEG
        assert requests.count('/tmpfs/auto.jpg') == 2
        assert media.stream_url('main').endswith(':8554/11')
        assert media.stream_url('sub').endswith(':8554/12')
        assert media.stream_url('snapshot') is None


@pytest.mark.asyncio
@pytest.mark.parametrize('status,body,error', [(401,b'',CameraAuthError),(500,b'',CameraError),(200,b'<html>login</html>',CameraError),(200,b'x'*(8*1024*1024+1),CameraError)])
async def test_bad_snapshots(status, body, error):
    async with media_server(body, status) as (media, _):
        with pytest.raises(error):
            await media.snapshot()


@pytest.mark.asyncio
async def test_oem_zero_padded_jpeg():
    async with media_server(JPEG + b'\x00' * 4096) as (media, _):
        assert await media.snapshot() == JPEG
    async with media_server(JPEG[:-2] + b'\x00' * 4096) as (media, _):
        with pytest.raises(CameraError):
            await media.snapshot()


def test_stream_credentials_are_encoded_and_not_needed_when_auth_disabled():
    from yarl import URL
    from types import SimpleNamespace
    media = CameraMedia(SimpleNamespace(base_url=URL('http://camera.local')), 'name@host', 'a:/?#b')
    media.rtsp_port = 554
    url = URL(media.stream_url('sub'))
    assert url.host == 'camera.local'
    assert url.user == 'name@host'
    assert url.password == 'a:/?#b'
    media.rtsp_auth = False
    assert URL(media.stream_url('sub')).user is None


def test_callback_without_active_web_request():
    assert callback_base(None, '192.0.2.10', 8123, False) == 'http://192.0.2.10:8123'
    assert callback_base('http://ha.local:8123/', '192.0.2.10', 8123) == 'http://ha.local:8123'
    assert callback_base(None, fallback='http://ha.local:8123') == 'http://ha.local:8123'


@pytest.mark.parametrize('url', ['https://ha.local', 'http://user:pass@ha.local', 'http://ha.local/path', 'http://ha.local?a=b'])
def test_invalid_callback(url):
    with pytest.raises(ValueError):
        callback_base(url)


def test_missing_callback_not_misreported_as_no_motion():
    with pytest.raises(ValueError):
        callback_base(None)
    with pytest.raises(ValueError):
        callback_base(None, '127.0.0.1', 8123)
