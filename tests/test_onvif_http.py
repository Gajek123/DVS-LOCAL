"""Real HTTP exchange with a local ONVIF service fixture."""
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from xml.etree import ElementTree as ET

import aiohttp
from aiohttp import web
import pytest

from dvs_client.onvif import OnvifPush, SOAP, WSNT, WSA, TT, TEV
from dvs_client.api import CameraError

NOTIFICATION = ('<wsnt:NotificationMessage><wsnt:Topic>tns1:VideoSource/MotionAlarm</wsnt:Topic>'
                '<wsnt:Message><tt:Message UtcTime="{stamp}" PropertyOperation="Changed">'
                '<tt:Source><tt:SimpleItem Name="Source" Value="VideoSourceToken"/></tt:Source>'
                '<tt:Data><tt:SimpleItem Name="State" Value="{value}"/></tt:Data></tt:Message>'
                '</wsnt:Message></wsnt:NotificationMessage>')


@asynccontextmanager
async def service(*, pullpoint=True, renew_fault=False, camera_skew=0, properties=None):
    calls = []
    queue = []
    port = None
    lease = ('<wsnt:CurrentTime>2026-11-29T19:00:00Z</wsnt:CurrentTime>'
             '<wsnt:TerminationTime>2026-11-29T19:01:00Z</wsnt:TerminationTime>')

    async def handle(request):
        root = ET.fromstring(await request.text())
        body = root.find(f"{{{SOAP}}}Body")
        operation = list(body)[0].tag.split('}')[-1]
        calls.append(operation)
        address = f'http://127.0.0.1:{port}/onvif/event_service'
        if operation == 'GetSystemDateAndTime':
            assert 'Security' not in await request.text()
            now = datetime.now(timezone.utc) + timedelta(seconds=camera_skew)
            payload = (f'<tt:UTCDateTime><tt:Time><tt:Hour>{now.hour}</tt:Hour><tt:Minute>{now.minute}</tt:Minute>'
                       f'<tt:Second>{now.second}</tt:Second></tt:Time><tt:Date><tt:Year>{now.year}</tt:Year>'
                       f'<tt:Month>{now.month}</tt:Month><tt:Day>{now.day}</tt:Day></tt:Date></tt:UTCDateTime>')
        elif operation == 'GetCapabilities':
            payload = f'<tt:Events><tt:XAddr>{address}</tt:XAddr></tt:Events>'
        elif operation == 'GetEventProperties':
            payload = properties or '<tt:SimpleItemDescription Name="IsMotion"/>'
        elif operation == 'CreatePullPointSubscription':
            if not pullpoint:
                return web.Response(status=400, text=f'<s:Envelope xmlns:s="{SOAP}"><s:Body><s:Fault/></s:Body></s:Envelope>')
            payload = (f'<tev:CreatePullPointSubscriptionResponse><tev:SubscriptionReference>'
                       f'<wsa:Address>http://127.0.0.1:{port}/onvif/PullSubManager?Idx=3</wsa:Address>'
                       f'</tev:SubscriptionReference>{lease}</tev:CreatePullPointSubscriptionResponse>')
        elif operation == 'PullMessages':
            assert request.query['Idx'] == '3'
            messages = ''.join(queue)
            queue.clear()
            payload = (f'<tev:PullMessagesResponse><tev:CurrentTime>2026-11-29T19:00:00Z</tev:CurrentTime>'
                       f'<tev:TerminationTime>2026-11-29T19:01:00Z</tev:TerminationTime>{messages}'
                       '</tev:PullMessagesResponse>')
        elif operation in ('Subscribe', 'Renew'):
            if operation == 'Renew' and renew_fault:
                return web.Response(status=500, text=f'<s:Envelope xmlns:s="{SOAP}"><s:Body><s:Fault/></s:Body></s:Envelope>')
            payload = lease
            if operation == 'Subscribe':
                assert root.findtext(f'.//{{{WSNT}}}ConsumerReference/{{{WSA}}}Address') == 'http://127.0.0.1:8123/api/webhook/test'
                payload += f'<wsnt:SubscriptionReference><wsa:Address>http://127.0.0.1:{port}/onvif/Subscription?Idx=7</wsa:Address></wsnt:SubscriptionReference>'
        elif operation == 'SetSynchronizationPoint':
            assert f'{TEV}/PullPointSubscription/SetSynchronizationPointRequest' in request.headers['Content-Type']
            queue.append(NOTIFICATION.format(stamp='2026-11-29T19:00:00Z', value='false'))
            payload = '<tev:SetSynchronizationPointResponse/>'
        else:
            assert operation == 'Unsubscribe'
            payload = '<wsnt:UnsubscribeResponse/>'
        return web.Response(text=f'<s:Envelope xmlns:s="{SOAP}" xmlns:wsnt="{WSNT}" xmlns:wsa="{WSA}" '
                                 f'xmlns:tt="{TT}" xmlns:tev="{TEV}"><s:Body>{payload}</s:Body></s:Envelope>')

    app = web.Application()
    app.router.add_post('/onvif/{tail:.*}', handle)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, '127.0.0.1', 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        async with aiohttp.ClientSession() as session:
            yield OnvifPush(session, '127.0.0.1', port, 'test', 'fixture', True), calls, queue
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_push_subscription_renewal_cleanup():
    async with service() as (client, calls, _):
        await client.discover()
        await client.subscribe('http://127.0.0.1:8123/api/webhook/test')
        assert client.subscription.query['Idx'] == '7'
        assert client.mode == 'push'
        await client.renew()
        await client.close()
        assert client.subscription is None and client.mode is None
        assert client.expires_at == 0
        assert calls == ['GetSystemDateAndTime', 'GetCapabilities', 'GetEventProperties',
                         'Subscribe', 'Renew', 'Unsubscribe']


@pytest.mark.asyncio
async def test_pullpoint_receives_motion_without_callback():
    async with service() as (client, calls, queue):
        await client.discover()
        await client.create_pullpoint()
        assert client.mode == 'pullpoint'
        await client.synchronize()
        events, count = await client.pull(wait=1)
        assert count == 1 and [value for _, value, _ in events] == [False]
        queue.append(NOTIFICATION.format(stamp='2026-11-29T19:00:05Z', value='true'))
        events, count = await client.pull(wait=1)
        assert [value for _, value, _ in events] == [True]
        events, count = await client.pull(wait=1)
        assert events == [] and count == 0
        await client.renew()
        await client.close()
        assert 'Subscribe' not in calls
        assert calls[-1] == 'Unsubscribe'


@pytest.mark.asyncio
async def test_pullpoint_tolerates_rejected_renew_while_lease_valid():
    async with service(renew_fault=True) as (client, _, _):
        await client.discover()
        await client.create_pullpoint()
        await client.renew()  # lease still ~60 s -> keep subscription
        assert client.subscription is not None
        client.expires_at = 0
        with pytest.raises(CameraError):
            await client.renew()


@pytest.mark.asyncio
async def test_motion_alarm_only_camera_is_accepted():
    props = '<tt:TopicSet><tns1:VideoSource xmlns:tns1="http://www.onvif.org/ver10/topics"><MotionAlarm/></tns1:VideoSource></tt:TopicSet>'
    async with service(properties=props) as (client, _, _):
        await client.discover()


@pytest.mark.asyncio
async def test_no_motion_topic_rejected():
    async with service(properties='<tt:SimpleItemDescription Name="LogicalState"/>') as (client, _, _):
        with pytest.raises(CameraError):
            await client.discover()


@pytest.mark.asyncio
async def test_clock_offset_follows_camera():
    async with service(camera_skew=3600) as (client, _, _):
        await client.discover()
        assert 3590 < client.clock_offset < 3610
    async with service(camera_skew=0) as (client, _, _):
        await client.discover()
        assert client.clock_offset == 0
