"""Motion parsing, region aggregation and subscription boundaries."""
from datetime import datetime, timezone
from xml.etree import ElementTree as ET

import pytest

from dvs_client.api import CameraError
from dvs_client.onvif import MotionState, OnvifPush, motion_events, parse_xml


def event(value="true", *, topic="tns1:RuleEngine/CellMotionDetector/Motion", region="1", stamp="2026-11-29T19:00:00Z"):
    return f'''<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:wsnt="http://docs.oasis-open.org/wsn/b-2" xmlns:tt="http://www.onvif.org/ver10/schema"><s:Body><wsnt:Notify><wsnt:NotificationMessage><wsnt:Topic>{topic}</wsnt:Topic><wsnt:Message><tt:Message UtcTime="{stamp}" PropertyOperation="Changed"><tt:Source><tt:SimpleItem Name="Rule" Value="{region}"/></tt:Source><tt:Data><tt:SimpleItem Name="IsMotion" Value="{value}"/></tt:Data></tt:Message></wsnt:Message></wsnt:NotificationMessage></wsnt:Notify></s:Body></s:Envelope>'''.encode()


def test_unknown_until_real_message_and_explicit_false():
    state = MotionState()
    assert state.value is None
    state.update(motion_events(b'<empty/>'))
    assert state.value is None
    state.update(motion_events(event()))
    assert state.value is True
    state.update(motion_events(event('false', stamp='2026-11-29T19:00:01Z')))
    assert state.value is False


def test_multiple_regions_and_out_of_order_events():
    state = MotionState()
    state.update(motion_events(event(region="1")))
    state.update(motion_events(event(region="2")))
    state.update(motion_events(event("false", region="1", stamp="2026-11-29T19:00:01Z")))
    assert state.value is True
    state.update(motion_events(event("false", region="2", stamp="2026-11-29T19:00:01Z")))
    assert state.value is False
    state.update(motion_events(event(region="1")))
    assert state.value is False


@pytest.mark.parametrize("value", ["", "yes", "2", "on"])
def test_unknown_boolean_is_not_false(value):
    assert motion_events(event(value)) == []


def test_unrelated_alarm_ignored():
    assert motion_events(event(topic="tns1:Device/Trigger/DigitalInput")) == []


@pytest.mark.parametrize("payload", [b'<!DOCTYPE a><a/>', b'<!ENTITY a "b"><a/>', b'<broken', b'x'*65537])
def test_bad_xml(payload):
    with pytest.raises(CameraError):
        parse_xml(payload)


def test_endpoint_never_leaks_credentials_to_reported_host():
    client = OnvifPush(None, "camera.local", 8080, "user", "secret")
    assert client._endpoint("http://other.local:8080/onvif/Subscription?Idx=0").host == "camera.local"
    for value in ("https://camera.local:8080/onvif/x", "http://camera.local:80/onvif/x", "http://camera.local:8080/admin", "http://u:p@camera.local:8080/onvif/x"):
        with pytest.raises(CameraError):
            client._endpoint(value)


def test_valid_and_invalid_lease():
    client = OnvifPush(None, "camera.local", 8080, "user", "secret")
    xml = '<root xmlns:n="http://docs.oasis-open.org/wsn/b-2"><n:CurrentTime>2026-11-29T19:00:00Z</n:CurrentTime><n:TerminationTime>2026-11-29T19:01:00Z</n:TerminationTime></root>'
    client._lease(ET.fromstring(xml))
    assert 29 < client.expires_at - client.renew_at < 31
    with pytest.raises(CameraError):
        client._lease(ET.fromstring('<root/>'))


def test_ws_security_digest_hides_password_and_escapes_username():
    client = OnvifPush(None, "camera.local", 8080, "a<b", "secret-password", True)
    security = client._security()
    assert "secret-password" not in security
    assert "a&lt;b" in security
    assert "PasswordDigest" in security
