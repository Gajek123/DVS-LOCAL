"""PTZ commands against a CGI fixture using the camera page's own URLs."""
from contextlib import asynccontextmanager
import time

import aiohttp
from aiohttp import web
import pytest

from dvs_client.api import CameraApi, CameraError


@asynccontextmanager
async def camera(*, motor=True, reply="[Succeed]set ok.", model="C6F0SgZ0N0PmL2"):
    calls = []

    async def param(request):
        cmds = request.query.getall("cmd")
        if cmds == ["getlampattrex", "getinfrared"]:
            return web.Response(text='var lamp_mode="0";\nvar infraredstat="auto";')
        if cmds == ["getserverinfo"]:
            return web.Response(text=f'var model="{model}";')
        if cmds == ["getmotorattr"]:
            if not motor:
                return web.Response(status=404, text="Error 404: Not Found\ninvalid request")
            return web.Response(text='var panspeed="0";\nvar tiltspeed="0";')
        if cmds == ["preset"]:
            calls.append(("preset", dict(request.query)))
            return web.Response(text=reply)
        return web.Response(status=404, text="Error 404: Not Found\ninvalid request")

    async def ptz(request):
        calls.append(("ptz", dict(request.query), time.monotonic()))
        return web.Response(text=reply)

    app = web.Application()
    app.router.add_get("/web/cgi-bin/hi3510/param.cgi", param)
    app.router.add_get("/web/cgi-bin/hi3510/ptzctrl.cgi", ptz)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        async with aiohttp.ClientSession() as session:
            yield CameraApi(session, "127.0.0.1", port, "test", "fixture"), calls
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_ptz_detected_only_with_motors():
    async with camera() as (api, calls):
        await api.discover()
        assert "ptz" in api.capabilities and api.motor == {"panspeed": "0", "tiltspeed": "0"}
        assert calls == []  # discovery never moves the camera
    # Bullet cameras answer getmotorattr too; the model code decides.
    async with camera(model="C6F0SoZ3N0PoL2") as (api, _):
        await api.discover()
        assert api.motor and "ptz" not in api.capabilities
    async with camera(motor=False, model="C6F0SoZ3N0PoL2") as (api, _):
        await api.discover()
        assert "ptz" not in api.capabilities and api.motor == {}


@pytest.mark.parametrize("model, expected", [
    ("C6F0SgZ0N0PmL2", True), ("C6F0SoZ3N0PoL2", False), (None, False), ("TestModel", False)])
def test_model_code(model, expected):
    from dvs_client.api import is_ptz_model
    assert is_ptz_model(model) is expected


@pytest.mark.asyncio
async def test_step_moves_then_always_stops():
    async with camera() as (api, calls):
        await api.ptz_step("left", 20, 0.3)
        (_, start, t0), (_, stop, t1) = calls
        assert start == {"-step": "0", "-act": "left", "-speed": "20"}
        assert stop == {"-step": "0", "-act": "stop", "-speed": "20"}
        assert 0.25 < t1 - t0 < 1.5


@pytest.mark.asyncio
async def test_presets_are_one_based_like_the_camera_page():
    async with camera() as (api, calls):
        await api.preset("save", 1)
        await api.preset("goto", 16)
        await api.preset("delete", 3)
        assert [c[1] for c in calls] == [
            {"cmd": "preset", "-act": "set", "-status": "1", "-number": "0"},
            {"cmd": "preset", "-act": "goto", "-status": "1", "-number": "15"},
            {"cmd": "preset", "-act": "set", "-status": "0", "-number": "2"},
        ]


@pytest.mark.asyncio
@pytest.mark.parametrize("call", [
    lambda api: api.ptz("spin", 10), lambda api: api.ptz("left", 0), lambda api: api.ptz("left", 64),
    lambda api: api.ptz_step("home", 10, 0.5), lambda api: api.ptz_step("up", 10, 30),
    lambda api: api.preset("goto", 0), lambda api: api.preset("goto", 17), lambda api: api.preset("move", 1),
])
async def test_invalid_commands_never_sent(call):
    async with camera() as (api, calls):
        with pytest.raises(ValueError):
            await call(api)
        assert calls == []


@pytest.mark.asyncio
async def test_rejected_command_is_error():
    async with camera(reply="[Error]Param error.") as (api, _):
        with pytest.raises(CameraError):
            await api.ptz("home", 10)
