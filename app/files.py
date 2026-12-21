"""Stream documents with a byte ceiling, pin verified IPs and refuse redirects."""

import ipaddress
import socket
import time
from urllib.parse import urlsplit
import httpx

from app import config

MAX_FILE = 12 * 1024 * 1024
MAX_BATCH = 64 * 1024 * 1024


def target(value):
    parsed = urlsplit(value)
    if not parsed.hostname or parsed.username or parsed.password or "\\" in value:
        raise ValueError("Bad URL")
    if (
        config.LOCAL_FIXTURES
        and f"{parsed.scheme}://{parsed.netloc}" == config.LOCAL_FIXTURES
        and parsed.hostname == "127.0.0.1"
    ):
        return httpx.URL(value), {}
    if parsed.scheme != "https" or parsed.port not in (None, 443):
        raise ValueError("HTTPS required")
    url = httpx.URL(value)
    if url.host != parsed.hostname:
        raise ValueError("Ambiguous host")
    addresses = [
        ipaddress.ip_address(r[4][0])
        for r in socket.getaddrinfo(url.host, 443, type=socket.SOCK_STREAM)
    ]
    if not addresses or any(not a.is_global or a.is_multicast for a in addresses):
        raise ValueError("Public address required")
    return url.copy_with(host=str(addresses[0])), dict(
        headers={"Host": url.host, "Accept-Encoding": "identity"},
        extensions={"sni_hostname": url.host},
    )


def download(value):
    url, options = target(value)
    data = bytearray()
    start = time.monotonic()
    with (
        httpx.Client(trust_env=False, timeout=12) as client,
        client.stream("GET", url, **options) as response,
    ):
        response.raise_for_status()
        for chunk in response.iter_raw(65536):
            if len(data) + len(chunk) > MAX_FILE or time.monotonic() - start > 30:
                raise ValueError("Download limit")
            data.extend(chunk)
    return bytes(data)
