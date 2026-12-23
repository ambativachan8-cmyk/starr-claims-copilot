"""Stream documents with a byte ceiling. Pin a verified public IP on every redirect hop."""

import ipaddress
import socket
import threading
import time
from contextlib import contextmanager
from urllib.parse import urljoin, urlsplit
import httpx

from app import config

MAX_FILE = 12 * 1024 * 1024
MAX_BATCH = 64 * 1024 * 1024
MAX_SECONDS = 30


# Reading the certificate store takes far longer than opening a connection, so do it once.
TLS = httpx.create_ssl_context(trust_env=False)

# IPv6 ranges that carry an IPv4 address inside, such as a cloud server's own 169.254 one.
WRAPPED_IPV4 = [ipaddress.ip_network(n) for n in ("64:ff9b::/96", "::/96")]


def is_public(address):
    wrapped = any(address in network for network in WRAPPED_IPV4)
    return address.is_global and not address.is_multicast and not wrapped


def target(value, attempt=0):
    """Return a URL pinned to one verified public address, plus the original host.
    A host can have several addresses and one can be down, so each attempt takes the next."""
    parsed = urlsplit(value)
    if not parsed.hostname or parsed.username or parsed.password or "\\" in value:
        raise ValueError("Bad URL")
    if (
        config.LOCAL_FIXTURES
        and f"{parsed.scheme}://{parsed.netloc}" == config.LOCAL_FIXTURES
        and parsed.hostname == "127.0.0.1"
    ):
        return httpx.URL(value), {}
    # The sender chose the link. We insist on a public address, never our own network.
    if (parsed.scheme, parsed.port or 443) not in (("https", 443), ("http", 80)):
        if (parsed.scheme, parsed.port) != ("http", None):
            raise ValueError("Standard web address required")
    url = httpx.URL(value)
    if url.host != parsed.hostname:
        raise ValueError("Ambiguous host")
    addresses = [
        ipaddress.ip_address(r[4][0])
        for r in socket.getaddrinfo(url.host, 443, type=socket.SOCK_STREAM)
    ]
    # Many small servers have no IPv6 route, so try IPv4 first.
    addresses.sort(key=lambda address: address.version)
    if not addresses or not all(map(is_public, addresses)):
        raise ValueError("Public address required")
    return url.copy_with(host=str(addresses[attempt % len(addresses)])), dict(
        headers={"Host": url.host, "Accept-Encoding": "identity"},
        extensions={"sni_hostname": url.host},
    )


def download(value):
    for attempt in range(3):
        try:
            return fetch(value, attempt)
        except (httpx.TransportError, httpx.HTTPStatusError) as error:
            if attempt == 2:
                status = getattr(getattr(error, "response", None), "status_code", 0)
                if status in (400, 401, 403, 404, 410):
                    # An expired link stays expired. Waiting would only delay the claim.
                    raise ValueError("Link refused") from error
                raise
            time.sleep(2**attempt)


@contextmanager
def deadline(client):
    """The timeout of 12 seconds is for each wait. A server that sends its headers one letter
    a second never reaches it and would hold the worker for hours. Closing ends the wait."""
    expired = threading.Event()
    timer = threading.Timer(MAX_SECONDS, lambda: (expired.set(), client.close()))
    timer.start()
    try:
        yield
    except (httpx.HTTPError, RuntimeError, OSError) as error:
        if expired.is_set():
            raise ValueError("Download limit") from error
        raise
    finally:
        timer.cancel()


def fetch(value, attempt=0, hops=3):
    url, options = target(value, attempt)
    data = bytearray()
    with (
        httpx.Client(verify=TLS, trust_env=False, timeout=12) as client,
        deadline(client),
        client.stream("GET", url, **options) as response,
    ):
        # Some 3xx answers, such as 304, give no other address. Those are refusals.
        if response.has_redirect_location and hops:
            return fetch(
                urljoin(value, response.headers["location"]), attempt, hops - 1
            )
        response.raise_for_status()
        for chunk in response.iter_raw(65536):
            if len(data) + len(chunk) > MAX_FILE:
                raise ValueError("Download limit")
            data.extend(chunk)
    return bytes(data)
