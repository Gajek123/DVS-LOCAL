"""Exercise the actual webhook handler over HTTP without installing HA."""
import importlib.util
import ipaddress
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace

import aiohttp
from aiohttp import web
import pytest


@pytest.fixture
def receiver(monkeypatch):
    # Only HA registration APIs are stubbed; parsing and HTTP bodies are real.
    for name in ('homeassistant', 'homeassistant.components',
                 'homeassistant.components.webhook', 'homeassistant.const',
                 'homeassistant.helpers', 'homeassistant.helpers.network'):
        monkeypatch.setitem(sys.modules, name, ModuleType(name))
    sys.modules['homeassistant.components.webhook'].async_generate_id = lambda: 'fixture'
    sys.modules['homeassistant.const'].EVENT_HOMEASSISTANT_STOP = 'stop'
    network = sys.modules['homeassistant.helpers.network']
    network.get_url = lambda *a, **k: 'http://127.0.0.1:8123'
    network.NoURLAvailableError = type('NoURLAvailableError', (Exception,), {})
    path = Path(__file__).parents[1] / 'custom_components/dvs_local/motion.py'
    spec = importlib.util.spec_from_file_location('dvs_client.receiver_fixture', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    instance = module.DvsMotion(None, SimpleNamespace(), None)
    instance.allowed_sources = {ipaddress.ip_address('127.0.0.1')}
    return instance


@pytest.mark.asyncio
async def test_real_notifications_and_invalid_payloads(receiver):
    async def handle(request):
        return await receiver.handle(None, 'fixture', request)
    app = web.Application()
    app.router.add_post('/notify', handle)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, '127.0.0.1', 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    url = f'http://127.0.0.1:{port}/notify'
    changes = []
    receiver.add_listener(lambda: changes.append(receiver.state.value))
    try:
        async with aiohttp.ClientSession() as session:
            for value in ('true', 'false'):
                body = f'''<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"
                    xmlns:wsnt="http://docs.oasis-open.org/wsn/b-2"
                    xmlns:tt="http://www.onvif.org/ver10/schema">
                    <s:Body><wsnt:Notify><wsnt:NotificationMessage>
                    <wsnt:Topic>tns1:RuleEngine/tt:CellMotionDetector/tt:Motion</wsnt:Topic>
                    <wsnt:Message><tt:Message PropertyOperation="Changed">
                    <tt:Data><tt:SimpleItem Name="IsMotion" Value="{value}"/></tt:Data>
                    </tt:Message></wsnt:Message></wsnt:NotificationMessage></wsnt:Notify>
                    </s:Body></s:Envelope>'''
                async with session.post(url, data=body) as response:
                    assert response.status == 200
                assert receiver.state.value is (value == 'true')
            assert changes == [True, False]
            assert receiver.status == 'receiving'
            assert receiver.last_event is not None
            async with session.post(url, data='<unknown/>') as response:
                assert response.status == 200
            assert receiver.notifications_ignored == 1
            async with session.post(url, data='broken xml') as response:
                assert response.status == 400
            assert receiver.notification_error == 'invalid_notification'
            assert receiver.notifications_received == 4
            assert receiver.state.value is False
            receiver.allowed_sources.clear()
            async with session.post(url, data='<unknown/>') as response:
                assert response.status == 403
            assert receiver.notifications_received == 4
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_run_loop_pullpoint_changes_entity_state(receiver):
    """Whole motion loop: discover -> PullPoint -> sync -> real state changes."""
    import asyncio
    from test_onvif_http import service, NOTIFICATION

    async with service() as (client, calls, queue):
        port = client.origin.port
        receiver.entry = SimpleNamespace(options={}, data={
            'host': '127.0.0.1', 'username': 'test', 'password': 'fixture'})
        receiver.api = SimpleNamespace(session=client.session, onvif={
            'ov_enable': '1', 'ov_port': str(port), 'ov_authflag': '0'})
        receiver.hass = SimpleNamespace()  # push/webhook must not be touched
        seen = []
        receiver.add_listener(lambda: seen.append(receiver.state.value))
        task = asyncio.create_task(receiver.run())
        try:
            for _ in range(100):
                if receiver.state.value is False:
                    break
                await asyncio.sleep(0.05)
            assert receiver.state.value is False
            assert receiver.active and receiver.mode == 'pullpoint'
            assert receiver.status == 'receiving'
            queue.append(NOTIFICATION.format(stamp='2026-11-29T19:00:05Z', value='true'))
            for _ in range(200):
                if receiver.state.value:
                    break
                await asyncio.sleep(0.05)
            assert receiver.state.value is True
            assert True in seen
            assert receiver.registered is False
        finally:
            task.cancel()
            with __import__('contextlib').suppress(asyncio.CancelledError):
                await task
        assert 'Subscribe' not in calls and calls[-1] == 'Unsubscribe'


def test_webhook_id_keeps_callback_short(receiver):
    """DVS firmware crashes its ONVIF service on ~100+ char consumer URLs."""
    limit = type(receiver).__init__.__globals__['MAX_CALLBACK_LENGTH']
    url = 'http://192.168.1.250:8123/api/webhook/' + receiver.hook_id
    assert len(url) <= limit <= 50
    assert len('/api/webhook/' + receiver.hook_id) <= 25
    assert receiver.hook_id.startswith('dvs') and len(receiver.hook_id) == 11


@pytest.mark.asyncio
async def test_hold_keeps_motion_on_between_camera_pulses(receiver):
    """Camera pulses true/false every few seconds; HA shows one continuous on."""
    import asyncio
    from test_onvif import event
    from dvs_client.onvif import motion_events
    receiver.entry = SimpleNamespace(options={'motion_hold': 1})
    seen = []
    receiver.add_listener(lambda: seen.append(receiver.value))
    receiver._apply(motion_events(event('true')), 0)
    receiver._apply(motion_events(event('false', stamp='2026-11-29T19:00:01Z')), 0)
    assert receiver.state.value is False and receiver.value is True
    await asyncio.sleep(0.6)
    receiver._apply(motion_events(event('true', stamp='2026-11-29T19:00:02Z')), 0)
    receiver._apply(motion_events(event('false', stamp='2026-11-29T19:00:03Z')), 0)
    await asyncio.sleep(0.6)
    assert receiver.value is True  # renewed by the second pulse
    await asyncio.sleep(0.6)
    assert receiver.value is False
    assert seen[-1] is False and False not in seen[:-1]
    receiver.entry = SimpleNamespace(options={'motion_hold': 0})
    receiver._apply(motion_events(event('true', stamp='2026-11-29T19:00:04Z')), 0)
    receiver._apply(motion_events(event('false', stamp='2026-11-29T19:00:05Z')), 0)
    assert receiver.value is False
    await receiver.stop()


@pytest.mark.asyncio
async def test_repair_issue_when_onvif_refuses(receiver, monkeypatch):
    """A dead ONVIF service (connection refused) raises a Repairs entry."""
    import asyncio, socket
    calls = []
    ir = ModuleType('homeassistant.helpers.issue_registry')
    ir.IssueSeverity = SimpleNamespace(WARNING='warning')
    ir.async_create_issue = lambda hass, domain, issue_id, **kw: calls.append(('create', issue_id, kw['translation_placeholders']))
    ir.async_delete_issue = lambda hass, domain, issue_id: calls.append(('delete', issue_id))
    monkeypatch.setitem(sys.modules, 'homeassistant.helpers.issue_registry', ir)
    monkeypatch.setattr(sys.modules['homeassistant.helpers'], 'issue_registry', ir, raising=False)
    run_globals = type(receiver).run.__globals__
    monkeypatch.setitem(run_globals, 'REPAIR_AFTER', 0)
    sock = socket.socket(); sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]; sock.close()
    async with aiohttp.ClientSession() as session:
        receiver.entry = SimpleNamespace(options={}, entry_id='e1', title='Cam', data={
            'host': '127.0.0.1', 'username': 'u', 'password': 'p'})
        receiver.api = SimpleNamespace(session=session, onvif={'ov_enable': '1', 'ov_port': str(port), 'ov_authflag': '0'})
        task = asyncio.create_task(receiver.run())
        for _ in range(100):
            if calls:
                break
            await asyncio.sleep(0.05)
        task.cancel()
        with __import__('contextlib').suppress(asyncio.CancelledError):
            await task
    assert receiver.error_code == 'connection_refused'
    assert calls[0] == ('create', 'onvif_unreachable_e1', {'name': 'Cam', 'port': str(port)})
    await receiver.stop()
    assert calls[-1] == ('delete', 'onvif_unreachable_e1')


@pytest.mark.asyncio
async def test_onvif_settings_unreadable_at_boot_are_retried(receiver, monkeypatch):
    """Camera booting: getonvifattr fails first, motion must not stay off."""
    import asyncio
    real_sleep = asyncio.sleep
    monkeypatch.setattr(asyncio, 'sleep', lambda *_: real_sleep(0))
    reads = []
    async def read_onvif():
        reads.append(1)
        if len(reads) < 2:
            raise type(receiver).run.__globals__['CameraError']('booting')
        receiver.api.onvif = {'ov_enable': '1', 'ov_port': '8080'}
    receiver.entry = SimpleNamespace(options={})
    receiver.api = SimpleNamespace(onvif={}, read_onvif=read_onvif)
    states = []
    receiver.add_listener(lambda: states.append((receiver.status, receiver.error_code)))
    assert await receiver._wait_for_onvif() == 8080
    assert states[0] == ('connection_error', 'onvif_settings_unavailable')
    assert len(reads) == 2
