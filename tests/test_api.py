"""Exercise the real HTTP client against an isolated CGI server."""
from contextlib import asynccontextmanager

import aiohttp
from aiohttp import web
import pytest

from dvs_client.api import CameraApi, CameraAuthError, CameraError, UnsupportedCamera, normalize_host, parse_variables


@asynccontextmanager
async def camera(*, status=200, body=None, apply=True, confirm=True, extended=False):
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
                    if "-lamp_mode" in data:
                        state["lamp_mode"] = data["-lamp_mode"]
                    if "-lamp_timeout" in data:
                        state["lamp_timeout"] = data["-lamp_timeout"]
                elif data["cmd"] == "setircutattr":
                    state["saradc_switch_value"] = data["-saradc_switch_value"]
                else:
                    state["infraredstat"] = data["-infraredstat"]
            return web.Response(text="[Succeed]set ok." if confirm else "[Error] failed")
        commands = request.query.getall("cmd")
        if len(commands) == 1:
            extra = {
                "getircutattr": {"saradc_switch_value": state.get("saradc_switch_value", "1000")},
                "getserverinfo": {"model": "TestModel", "softVersion": "TestFirmware", "hardVersion": "1", "sdstatus": "out"},
                "getonvifattr": {"ov_enable": "1", "ov_port": "8080", "ov_authflag": "0"},
            }.get(commands[0], {}) if extended else {}
            return web.Response(text="\n".join(f'var {key}="{value}";' for key, value in extra.items()))
        assert commands == ["getlampattrex", "getinfrared"]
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


@pytest.mark.asyncio
async def test_capability_discovery_and_number_writes():
    async with camera(extended=True) as (api, state, writes):
        initial = await api.discover()
        assert initial.model == "TestModel"
        assert api.onvif["ov_port"] == "8080"
        assert "ir_threshold" in api.capabilities
        assert (await api.set_number("lamp_timeout", 31)).lamp_timeout == 31
        assert (await api.set_number("ir_threshold", 999)).ir_threshold == 999
        assert state["lamp_mode"] == "1"
        assert writes == [{"cmd": "setlampattrex", "-lamp_timeout": "31"},
                          {"cmd": "setircutattr", "-saradc_switch_value": "999"}]
        for kind, value in (("lamp_timeout", 0), ("lamp_timeout", 301), ("ir_threshold", 1025), ("ir_threshold", 1.5)):
            with pytest.raises(ValueError):
                await api.set_number(kind, value)
        assert len(writes) == 2


@pytest.mark.asyncio
async def test_missing_optional_capabilities_do_not_break_setup():
    async with camera() as (api, _, __):
        initial = await api.discover()
        assert initial.lamp_mode == "full_color"
        assert "ir_threshold" not in api.capabilities
        assert "model" not in api.capabilities
        assert api.onvif == {}
        with pytest.raises(ValueError):
            await api.set_number("ir_threshold", 1000)


@pytest.mark.asyncio
async def test_ir_only_camera():
    async with camera(body='var infraredstat="auto";') as (api, _, __):
        state = await api.read()
        assert state.lamp_mode is None
        assert state.infrared_mode == "auto"


@pytest.mark.asyncio
async def test_number_write_ignored_is_failure():
    async with camera(extended=True, apply=False) as (api, _, __):
        await api.discover()
        with pytest.raises(CameraError, match="did not retain"):
            await api.set_number("lamp_timeout", 31)
