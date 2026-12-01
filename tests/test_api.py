"""Exercise the real HTTP client against an isolated CGI server."""
from contextlib import asynccontextmanager

import aiohttp
from aiohttp import web
import pytest

from dvs_client.api import CameraApi, CameraAuthError, CameraError, UnsupportedCamera, normalize_host, parse_variables


@asynccontextmanager
async def camera(*, status=200, body=None, apply=True, confirm=True):
    state = {"lamp_mode": "1", "infraredstat": "auto", "lamp_timeout": "30"}
    writes = []

    async def handler(request):
        assert request.headers["Authorization"] == "Basic dGVzdDpmaXh0dXJl"
        if status != 200:
            return web.Response(status=status)
        if body is not None:
            return web.Response(text=body)
        if request.method == "POST":
            data = await request.post()
            writes.append(dict(data))
            if apply:
                if data["cmd"] == "setlampattrex":
                    state["lamp_mode"] = data["-lamp_mode"]
                else:
                    state["infraredstat"] = data["-infraredstat"]
            return web.Response(text="[Succeed]set ok." if confirm else "[Error] failed")
        assert request.query.getall("cmd") == ["getlampattrex", "getinfrared"]
        return web.Response(text="\n".join(f'var {key}="{value}";' for key, value in state.items()))

    app = web.Application()
    app.router.add_route("*", "/web/cgi-bin/hi3510/param.cgi", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        async with aiohttp.ClientSession() as session:
            yield CameraApi(session, "127.0.0.1", port, "test", "fixture"), state, writes
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_read_and_write_preserve_other_settings():
    async with camera() as (api, state, writes):
        assert (await api.read()).lamp_mode == "full_color"
        for option in ("smart", "normal", "full_color"):
            assert (await api.set_mode("lamp_mode", option)).lamp_mode == option
        assert state["lamp_timeout"] == "30"
        assert all(set(w) == {"cmd", "-lamp_mode"} for w in writes)


@pytest.mark.asyncio
async def test_infrared_requires_normal_and_roundtrips():
    async with camera() as (api, state, writes):
        with pytest.raises(CameraError, match="requires normal"):
            await api.set_mode("infrared_mode", "off")
        assert writes == []
        await api.set_mode("lamp_mode", "normal")
        for option in ("on", "off", "auto"):
            assert (await api.set_mode("infrared_mode", option)).infrared_mode == option


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 403])
async def test_auth_status(status):
    async with camera(status=status) as (api, _, __):
        with pytest.raises(CameraAuthError):
            await api.read()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [302, 500, 503])
async def test_http_errors(status):
    async with camera(status=status) as (api, _, __):
        with pytest.raises(CameraError, match=f"HTTP {status}"):
            await api.read()


@pytest.mark.asyncio
@pytest.mark.parametrize("body,error", [
    ("Error: username or password error,please input again.", CameraAuthError),
    ("<html>Login</html>", UnsupportedCamera),
    ('var lamp_mode="9"; var infraredstat="auto";', UnsupportedCamera),
    ("x" * 70000, CameraError),
])
async def test_bad_responses(body, error):
    async with camera(body=body) as (api, _, __):
        with pytest.raises(error):
            await api.read()


@pytest.mark.asyncio
async def test_unapplied_write_is_not_reported_as_success():
    async with camera(apply=False) as (api, _, __):
        with pytest.raises(CameraError, match="did not retain"):
            await api.set_mode("lamp_mode", "smart")


@pytest.mark.asyncio
async def test_rejected_write():
    async with camera(confirm=False) as (api, _, __):
        with pytest.raises(CameraError, match="did not confirm"):
            await api.set_mode("lamp_mode", "smart")


@pytest.mark.asyncio
async def test_invalid_values_never_sent():
    async with camera() as (api, _, writes):
        with pytest.raises(ValueError):
            await api.set_mode("lamp_mode", "unexpected")
        with pytest.raises(ValueError):
            await api.set_mode("other", "normal")
        assert writes == []


@pytest.mark.asyncio
async def test_two_cameras_are_independent():
    async with camera() as (first, _, __), camera() as (second, _, __):
        await first.set_mode("lamp_mode", "smart")
        assert (await second.read()).lamp_mode == "full_color"


@pytest.mark.parametrize("host", ["http://camera", "camera/path", "user@camera", "", "a b", "-camera"])
def test_host_validation(host):
    with pytest.raises(ValueError):
        normalize_host(host)


def test_literal_parser_and_ipv6():
    assert normalize_host("2001:db8::1") == "2001:db8::1"
    assert normalize_host(" CAMERA.local. ") == "camera.local"
    assert parse_variables('var lamp_mode="1"; alert("ignored");') == {"lamp_mode": "1"}
