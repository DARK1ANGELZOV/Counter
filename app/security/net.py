"""Network identity of a request: the client address we can trust, and YooKassa's notification addresses."""
from __future__ import annotations

import ipaddress
from functools import lru_cache

from starlette.requests import HTTPConnection

# nginx runs on the same host and is the only proxy in front of the app.
TRUSTED_PROXIES = frozenset({"127.0.0.1", "::1"})

# https://yookassa.ru/developers/using-api/webhooks — «Проверка подлинности уведомлений»
YOOKASSA_NETS = ("185.71.76.0/27", "185.71.77.0/27", "77.75.153.0/25", "77.75.156.11/32", "77.75.156.35/32",
                 "77.75.154.128/25", "2a02:5180::/32")


@lru_cache(maxsize=1)
def _yookassa_networks() -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    return tuple(ipaddress.ip_network(n) for n in YOOKASSA_NETS)


def client_ip(conn: HTTPConnection) -> str:
    """Real client address. X-Real-IP is honoured only when the direct peer is our own nginx;
    anyone else could put any value there (and dodge rate limits or the webhook IP check)."""
    peer = conn.client.host if conn.client else ""
    if peer in TRUSTED_PROXIES:
        return conn.headers.get("x-real-ip") or peer
    return peer or "unknown"


def yookassa_ip(ip: str | None) -> bool:
    try:
        addr = ipaddress.ip_address(ip or "")
    except ValueError:
        return False
    return any(addr in net for net in _yookassa_networks())
