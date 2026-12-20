"""Network safety helpers.

The agent's web_fetch tool takes URLs chosen by an LLM, which may in turn
come from untrusted web pages. Without a guard that is a server-side request
forgery (SSRF) hole: the model could be steered into reading localhost
services or cloud metadata endpoints (169.254.169.254).
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlparse

ALLOWED_SCHEMES = {"http", "https"}


class UnsafeURLError(ValueError):
    """Raised when a URL points somewhere the agent must not reach."""


def is_public_ip(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return not (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


async def resolve_host(host: str) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return sorted({info[4][0] for info in infos})


async def assert_public_url(url: str) -> None:
    """Raise UnsafeURLError unless every address the host resolves to is public."""
    parsed = urlparse(url)
    if parsed.scheme not in ALLOWED_SCHEMES:
        raise UnsafeURLError("URL must be http:// or https://")
    if not parsed.hostname:
        raise UnsafeURLError("URL has no host")

    try:
        addresses = await resolve_host(parsed.hostname)
    except socket.gaierror as e:
        raise UnsafeURLError(f"Cannot resolve host {parsed.hostname}: {e}") from e

    if not addresses:
        raise UnsafeURLError(f"Host {parsed.hostname} has no addresses")

    blocked = [ip for ip in addresses if not is_public_ip(ip)]
    if blocked:
        raise UnsafeURLError(
            f"Blocked non-public address for {parsed.hostname}: {', '.join(blocked)}"
        )
