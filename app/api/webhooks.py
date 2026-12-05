"""Inbound notifications: YooKassa (per shop) and Telegram. Bodies are never trusted for money decisions:
the payment status is re-read through the shop's own gateway inside service.handle_webhook."""
from __future__ import annotations

import asyncio
import hmac
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app.config import get_settings
from app.security.net import client_ip, yookassa_ip

router = APIRouter(tags=["webhooks"])
log = logging.getLogger("prilavok.webhooks")


@router.post("/webhooks/yookassa/{shop_id}")
async def yookassa_webhook(shop_id: str, request: Request) -> dict[str, Any]:
    from app.audit import logger as audit
    from app.merchants import registry
    from app.payments import service
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(400, "bad json") from None
    if not isinstance(body, dict):
        raise HTTPException(400, "bad body")
    shop = await run_in_threadpool(registry.get_shop, shop_id)
    ip = client_ip(request)
    if shop["payment_mode"] == "yookassa_mcp" and get_settings().webhook_ip_check and not yookassa_ip(ip):
        await run_in_threadpool(lambda: audit.log(kind="webhook", source="real", status="forbidden_ip", shop_id=shop_id,
                                                  tool=str(body.get("event")), args={"ip": ip}))
        raise HTTPException(403, "notification source is not a YooKassa address")
    return await run_in_threadpool(service.handle_webhook, shop_id, body, ip)


def _handle_tg(upd: dict[str, Any]) -> None:
    from app import tg
    try:
        tg.handle_update(upd)
    except Exception:
        log.exception("telegram update failed", extra={"fields": {"update_id": upd.get("update_id")}})


@router.post("/tg/webhook", include_in_schema=False)
async def tg_webhook(request: Request) -> dict[str, Any]:
    """Telegram updates. Only Telegram knows the secret header (derived from the bot token)."""
    from app import tg
    if not tg.enabled() or not hmac.compare_digest(request.headers.get("x-telegram-bot-api-secret-token", ""), tg.secret()):
        raise HTTPException(403, "forbidden")
    upd = await request.json()
    asyncio.get_running_loop().run_in_executor(None, _handle_tg, upd)  # answer Telegram at once, work in background
    return {"ok": True}


class WebAppIn(BaseModel):
    init_data: str = Field(min_length=10, max_length=4096)


@router.post("/api/tg/webapp")
async def tg_webapp(body: WebAppIn) -> dict[str, Any]:
    """Mini App inside Telegram: initData is checked by HMAC; the page gets this Telegram user's session."""
    from app import tg
    r = await run_in_threadpool(tg.webapp_session, body.init_data)
    if not r:
        raise HTTPException(403, "Подпись Telegram не прошла проверку")
    return {"session_id": r["session_id"]}
