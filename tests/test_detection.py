"""Camera-side motion detection controls against a CGI fixture.

Values and parameter names mirror the tested camera's own pages
(md.html / alarmsmd.html, firmware V30.11.5.16.3-20241105).
"""
from contextlib import asynccontextmanager

import aiohttp
from aiohttp import web
import pytest

from dvs_client.api import CameraApi, CameraError


@asynccontextmanager
async def camera(*, detection=True, apply=True):
    state = {"lamp_mode": "0", "infraredstat": "auto",
             "m1_enable": "1", "m1_x": "0", "m1_y": "72", "m1_w": "2880", "m1_h": "1548",
             "m1_sensitivity": "50", "m1_threshold": "0",
             "smd_enable": "1", "smd_type": "0", "smd_rect": "1", "smd_gthresh": "50",
             "md_alarm_type": "on"}
    writes = []
    groups = {"getmdattr": ("m1_",), "getsmdattr": ("smd_enable",),
              "getsmdex": ("smd_type", "smd_rect", "smd_gthresh")}

    async def handler(request):
        if request.method == "POST":
            data = await request.post()
            writes.append(list(data.items()))
            cmd = data["cmd"]
            if apply:
                if cmd == "setmdattr":
                    assert data["-name"] == "1" and data["-chn"] == "1"
                    for key, field in (("x", "x"), ("y", "y"), ("w", "w"), ("h", "h"),
                                       ("s", "sensitivity"), ("t", "threshold"), ("enable", "enable")):
                        state[f"m1_{field}"] = data[f"-{key}"]
                elif cmd == "setsmdattr":
                    state["smd_enable"] = data["-smd_enable"]
                elif cmd == "setsmdex":
                    for key in ("smd_type", "smd_rect", "smd_gthresh"):
                        state[key] = data[f"-{key}"]
                elif cmd == "setmdalarm":
                    assert data["-aname"] == "type"
                    state["md_alarm_type"] = data["-switch"]
            return web.Response(text="[Succeed]set ok.")
        commands = request.query.getall("cmd")
        if commands == ["getlampattrex", "getinfrared"]:
            keys = ("lamp_mode", "infraredstat")
        elif not detection:
            return web.Response(status=404, text="Error 404: Not Found")
        elif commands == ["getmdalarm"]:
            keys = ("md_alarm_type",) if request.query.get("-aname") == "type" else ()
        else:
            prefixes = groups.get(commands[0], ())
            keys = [k for k in state if k.startswith(prefixes)] if prefixes else []
        return web.Response(text="\n".join(f'var {k}="{state[k]}";' for k in keys))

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
async def test_detection_state_is_read():
    async with camera() as (api, _, _):
        state = await api.discover()
        assert (state.md_enabled, state.md_sensitivity, state.detection_type) == (True, 50, "human")
        assert {"md_enabled", "md_sensitivity", "detection_type"} <= api.capabilities


@pytest.mark.asyncio
async def test_sensitivity_and_switch_keep_area():
    async with camera() as (api, state, writes):
        await api.discover()
        assert (await api.set_motion_detection(sensitivity=80)).md_sensitivity == 80
        assert (await api.set_motion_detection(enabled=False)).md_enabled is False
        assert (await api.set_motion_detection(enabled=True)).md_enabled is True
        assert (state["m1_x"], state["m1_y"], state["m1_w"], state["m1_h"]) == ("0", "72", "2880", "1548")
        assert state["m1_sensitivity"] == "80"
        assert [k for k, _ in writes[0]] == ["cmd", "-name", "-x", "-y", "-w", "-h", "-s", "-t", "-enable", "-chn"]


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [0, 101, 50.5, True])
async def test_invalid_sensitivity_never_sent(value):
    async with camera() as (api, _, writes):
        await api.discover()
        with pytest.raises(ValueError):
            await api.set_motion_detection(sensitivity=value)
        assert writes == []


@pytest.mark.asyncio
async def test_detection_type_roundtrip():
    async with camera() as (api, state, _):
        await api.discover()
        assert (await api.set_detection_type("all")).detection_type == "all"
        assert (state["smd_enable"], state["md_alarm_type"]) == ("0", "off")
        for option, code in (("human_vehicle", "1"), ("human_pet", "2"), ("human_vehicle_pet", "3"), ("human", "0")):
            assert (await api.set_detection_type(option)).detection_type == option
            assert (state["smd_enable"], state["smd_type"], state["md_alarm_type"]) == ("1", code, "on")
        assert (state["smd_rect"], state["smd_gthresh"]) == ("1", "50")
        with pytest.raises(ValueError):
            await api.set_detection_type("face")


@pytest.mark.asyncio
async def test_ignored_write_is_failure():
    async with camera(apply=False) as (api, _, _):
        await api.discover()
        with pytest.raises(CameraError, match="retain"):
            await api.set_motion_detection(enabled=False)


@pytest.mark.asyncio
async def test_camera_without_detection_api():
    async with camera(detection=False) as (api, _, writes):
        state = await api.discover()
        assert state.md_enabled is None and state.detection_type is None
        assert "md_enabled" not in api.capabilities
        with pytest.raises(ValueError):
            await api.set_motion_detection(enabled=False)
        with pytest.raises(ValueError):
            await api.set_detection_type("all")
        assert writes == []


@pytest.mark.asyncio
async def test_unchanged_settings_are_not_written():
    """The tested camera restarts after detection writes; skip no-op writes."""
    async with camera() as (api, _, writes):
        await api.discover()
        await api.set_motion_detection(enabled=True, sensitivity=50)
        await api.set_detection_type("human")
        assert writes == []
        await api.set_detection_type("human_pet")
        assert [w[0][1] for w in writes] == ["setsmdex"]
