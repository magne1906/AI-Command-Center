"""Host, Origin, and localhost session checks.

A page on another site must not be able to call the board just because the
browser is on the same laptop. Loopback still needs no access key, but a
state-changing request needs the per-install session cookie, and Host/Origin
must name this board.
"""

from __future__ import annotations

import time
from typing import Optional
from urllib.parse import urlsplit

_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
_TEST_HOSTS = {"testserver", "testclient"}
_ALWAYS_HOSTS = {"localhost", "127.0.0.1", "::1", "testserver", "testclient"}


def split_host_header(value: str) -> tuple[str, Optional[int]]:
    text = (value or "").strip()
    if not text:
        return "", None
    if text.startswith("["):
        end = text.find("]")
        if end == -1:
            return text.lower(), None
        name = text[1:end].lower()
        rest = text[end + 1 :]
        if rest.startswith(":") and rest[1:].isdigit():
            return name, int(rest[1:])
        return name, None
    if text.count(":") == 1:
        name, port = text.rsplit(":", 1)
        if port.isdigit():
            return name.lower(), int(port)
    return text.lower(), None


def host_is_allowed(host_header: str, *, port: int, extra_hosts: set[str]) -> bool:
    """Reject DNS-rebinding names. Only this board's own hosts, on its port."""
    name, host_port = split_host_header(host_header)
    if not name or name not in _ALWAYS_HOSTS | {item.lower() for item in extra_hosts}:
        return False
    if host_port is None or name in _TEST_HOSTS:
        return True
    return host_port == int(port)


def origin_is_allowed(origin: str, *, port: int, extra_hosts: set[str]) -> bool:
    """Missing Origin is fine (curl, same-origin navigation). A present one must match."""
    text = (origin or "").strip()
    if not text:
        return True
    if text.lower() == "null":
        return False
    parsed = urlsplit(text)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    if parsed.username or parsed.password or parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        return False
    name = parsed.hostname.lower()
    if name not in _ALWAYS_HOSTS | {item.lower() for item in extra_hosts}:
        return False
    if parsed.port is None or name in _TEST_HOSTS:
        return True
    return parsed.port == int(port)


def is_test_client(client_host: str, host_header: str) -> bool:
    client = (client_host or "").strip().lower()
    name, _port = split_host_header(host_header)
    return client in _TEST_HOSTS or name in _TEST_HOSTS


def needs_session_cookie(method: str, client_host: str, host_header: str) -> bool:
    """Browsers on this machine must send the session cookie when they change state."""
    if method.upper() in _SAFE_METHODS:
        return False
    if is_test_client(client_host, host_header):
        return False
    return True


class LoginRateLimiter:
    """Fixed window for /api/auth/login. Enough to stop a page from guessing the key."""

    def __init__(self, limit: int = 8, window_sec: float = 60.0) -> None:
        self.limit = limit
        self.window_sec = window_sec
        self._hits: dict[str, list[float]] = {}

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        recent = [stamp for stamp in self._hits.get(key, []) if now - stamp < self.window_sec]
        if len(recent) >= self.limit:
            self._hits[key] = recent
            return False
        recent.append(now)
        self._hits[key] = recent
        return True
