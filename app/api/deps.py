"""Shared request dependencies: who is calling (admin, shop, buyer session) and how often."""
from __future__ import annotations

import hmac
from collections.abc import Callable
from typing import Any

from fastapi import Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from app.config import get_settings
from app.security.net import client_ip
from app.security.ratelimit import LIMITS

_TOO_MANY = {
    "ext_check": "Слишком много проверок, попробуйте через минуту",
    "voice_stt": "Слишком много голосовых запросов, попробуйте через минуту",
    "voice_tts": "Слишком много голосовых запросов, попробуйте через минуту",
}


def admin_ok(token: str | None) -> bool:
    expected = get_settings().admin_token
    return bool(expected and token and hmac.compare_digest(token, expected))


def require_admin(x_admin_token: str | None = Header(default=None)) -> None:
    if not admin_ok(x_admin_token):
        raise HTTPException(401, "Нужен X-Admin-Token")


def require_shop(x_shop_key: str | None = Header(default=None)) -> str:
    """The shop's own cabinet key (only its hash is stored). Returns the shop id."""
    from app.merchants import cabinet
    sid = cabinet.shop_by_key(x_shop_key)
    if not sid:
        raise HTTPException(401, "Нужен ключ кабинета магазина (X-Shop-Key)")
    return sid


def rate_limited(name: str) -> Callable[[Request], None]:
    """Dependency: per-client-address limit of the named kind (see app.security.ratelimit.LIMITS)."""
    lim = LIMITS[name]

    def _dep(request: Request) -> None:
        if not lim.allow(client_ip(request)):
            raise HTTPException(429, _TOO_MANY.get(name, "Слишком много запросов, попробуйте через минуту"),
                                headers={"Retry-After": str(int(lim.window_s))})
    return _dep


async def buyer_of(sid: str) -> dict[str, Any]:
    """The buyer behind a session id. The session id is the buyer's bearer secret (unknown id → 404)."""
    from app.agents import buyer_agent
    return await run_in_threadpool(buyer_agent.load_session, sid)
