"""Decide which clients must present the remote access key."""

from __future__ import annotations

import ipaddress
from typing import Any, Optional

_LOOPBACK_NAMES = {"", "localhost", "testserver", "testclient", "::1", "[::1]"}
_TAILSCALE_CGNAT = ipaddress.ip_network("100.64.0.0/10")


def _ip(host: str) -> Optional[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    text = (host or "").strip().strip("[]")
    if "%" in text:
        text = text.split("%", 1)[0]
    try:
        return ipaddress.ip_address(text)
    except ValueError:
        return None


def is_loopback_host(host: str) -> bool:
    name = (host or "").strip().lower()
    if name in _LOOPBACK_NAMES or name.startswith("127."):
        return True
    addr = _ip(name)
    return bool(addr and addr.is_loopback)


def is_lan_host(host: str) -> bool:
    """Private Wi-Fi ranges and Tailscale's CGNAT block. Public addresses are not LAN."""
    addr = _ip(host)
    if addr is None:
        return False
    if addr.version == 4 and addr in _TAILSCALE_CGNAT:
        return True
    return bool(addr.is_private or addr.is_link_local)


def is_proxied_request(headers: Any) -> bool:
    """A reverse proxy in front of the board. Those clients are not localhost."""
    return bool(headers.get("cf-connecting-ip") or headers.get("x-forwarded-for"))


def requires_access_key(client_host: str, headers: Any, *, trust_lan: bool) -> bool:
    """Loopback is open. Everyone else needs the key unless LAN trust is explicitly on.

    Proxy headers always require the key, even when the TCP peer is 127.0.0.1,
    because that is how an internet tunnel reaches the board.
    """
    if is_proxied_request(headers):
        return True
    if is_loopback_host(client_host):
        return False
    if trust_lan and is_lan_host(client_host):
        return False
    return True
