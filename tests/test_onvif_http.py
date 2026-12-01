"""Real HTTP exchange with a local ONVIF service fixture."""
from contextlib import asynccontextmanager
from xml.etree import ElementTree as ET

import aiohttp
from aiohttp import web
import pytest

from dvs_client.onvif import OnvifPush, SOAP, WSNT, WSA, TT, TEV
from dvs_client.api import CameraError


@asynccontextmanager
async def service():
    calls = []
    port = None

    async def handle(request):
        root = ET.fromstring(await request.text())
        body = root.find(f"{{{SOAP}}}Body")
        operation = list(body)[0].tag.split('}')[-1]
        calls.append(operation)
        address = f'http://127.0.0.1:{port}/onvif/event_service'
        if operation == 'GetCapabilities':
            payload = f'<tt:Events><tt:XAddr>{address}</tt:XAddr></tt:Events>'
        elif operation == 'GetEventProperties':
            payload = '<tt:SimpleItemDescription Name="IsMotion"/>'
        elif operation in ('Subscribe', 'Renew'):
            payload = '<wsnt:CurrentTime>2026-11-29T19:00:00Z</wsnt:CurrentTime><wsnt:TerminationTime>2026-11-29T19:01:00Z</wsnt:TerminationTime>'
            if operation == 'Subscribe':
                assert root.findtext(f'.//{{{WSNT}}}ConsumerReference/{{{WSA}}}Address') == 'http://127.0.0.1:8123/api/webhook/test'
                payload += f'<wsnt:SubscriptionReference><wsa:Address>http://127.0.0.1:{port}/onvif/Subscription?Idx=7</wsa:Address></wsnt:SubscriptionReference>'
            else:
                assert request.query['Idx'] == '7'
        else:
            assert operation == 'Unsubscribe'
            payload = '<wsnt:UnsubscribeResponse/>'
        return web.Response(text=f'<s:Envelope xmlns:s="{SOAP}" xmlns:wsnt="{WSNT}" xmlns:wsa="{WSA}" xmlns:tt="{TT}"><s:Body>{payload}</s:Body></s:Envelope>')

    app = web.Application()
    app.router.add_post('/onvif/{tail:.*}', handle)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, '127.0.0.1', 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        async with aiohttp.ClientSession() as session:
            yield OnvifPush(session, '127.0.0.1', port, 'test', 'fixture'), calls
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_subscription_renewal_cleanup():
    async with service() as (client, calls):
        await client.discover()
        await client.subscribe('http://127.0.0.1:8123/api/webhook/test')
        assert client.subscription.query['Idx'] == '7'
        await client.renew()
        await client.close()
        assert client.subscription is None
        assert client.expires_at == 0
        assert calls == ['GetCapabilities', 'GetEventProperties', 'Subscribe', 'Renew', 'Unsubscribe']
