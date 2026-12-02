"""Validate callback addresses without depending on a current HTTP request."""
import ipaddress
from yarl import URL


def callback_base(override, local_ip=None, port=None, use_ssl=False, fallback=None):
    if override:
        url = URL(override.strip())
    elif local_ip and port and not use_ssl:
        address = ipaddress.ip_address(str(local_ip))
        if address.is_unspecified or address.is_loopback:
            raise ValueError('No routable local HA address')
        url = URL.build(scheme='http', host=str(address), port=int(port))
    elif fallback:
        url = URL(fallback)
    else:
        raise ValueError('A local HTTP callback URL is required')
    if (url.scheme != 'http' or not url.host or url.user is not None or
            url.path not in ('', '/') or url.query_string or url.fragment):
        raise ValueError('A local HTTP callback URL is required')
    return str(url).rstrip('/')
