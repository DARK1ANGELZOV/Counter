"""Buyer API of the web app. A buyer is identified by the session id (bearer secret kept by the page);
every read is filtered by that session's buyer_id, so one buyer never sees another's data."""
from __future__ import annotations

import json
import secrets
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app import db
from app.api.deps import buyer_of, rate_limited

router = APIRouter(prefix="/api", tags=["buyer"])


class ChatIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    near: str | None = Field(default=None, max_length=120)
    # the site's language (static/i18n.js): with "en" the assistant answers in English; the catalogs stay Russian
    lang: Literal["ru", "en"] = "ru"


class NewSessionIn(BaseModel):
    # «Новый диалог»: the same buyer (orders, saved cards, returns) with an empty conversation.
    # The old session id is the bearer secret of that buyer, so presenting it proves the right to continue as them.
    same_buyer_as: str | None = Field(default=None, max_length=40)
    # The shop's widget: the dialog works with this one shop's catalog only (enforced in code, see tools.SCOPE).
    shop_scope: str | None = Field(default=None, max_length=80)
    # the live demo on the /business page: the dialog is marked so it never counts for the shop (stats, limits)
    demo: bool = False


class ToolIn(BaseModel):
    arguments: dict[str, Any] = {}


@router.post("/chat/session", dependencies=[Depends(rate_limited("chat_session"))])
async def chat_session(body: NewSessionIn | None = None) -> dict[str, Any]:
    from app.agents import buyer_agent
    buyer = (await buyer_of(body.same_buyer_as))["buyer_id"] if body and body.same_buyer_as else None
    scope = body.shop_scope if body and body.shop_scope else None
    if scope:
        from app.merchants import registry
        try:
            shop = await run_in_threadpool(registry.get_shop, scope)
        except Exception as e:  # unknown shop id
            raise HTTPException(404, "Магазин не найден") from e
        if shop["status"] != "active":
            raise HTTPException(404, "Магазин не найден")
    if scope and body and body.demo and not buyer:
        buyer = "demo:" + secrets.token_hex(8)
    return await run_in_threadpool(buyer_agent.new_session, buyer, scope)


@router.get("/chat/{sid}")
async def chat_get(sid: str) -> dict[str, Any]:
    s = await buyer_of(sid)
    return {"session_id": sid, "buyer_id": s["buyer_id"], "scope_shop": s.get("scope_shop"), "transcript": s["transcript"]}


@router.get("/chat/{sid}/progress")
async def chat_progress(sid: str) -> dict[str, Any]:
    """What the agent is doing right now in this session (tool names in call order), for the «Енот за работой» panel."""
    from app.agents import buyer_agent
    await buyer_of(sid)  # only the owner of the session id can watch it
    return buyer_agent.progress(sid)


@router.post("/chat/{sid}", dependencies=[Depends(rate_limited("chat_message"))])
async def chat_post(sid: str, body: ChatIn) -> dict[str, Any]:
    from app.agents import buyer_agent
    return {"events": await run_in_threadpool(buyer_agent.chat, sid, body.text, body.near, body.lang)}


@router.get("/view/{sid}/dialogs")
async def view_dialogs(sid: str) -> list[dict[str, Any]]:
    """This buyer's dialogs (newest first) with their texts, for «История» and its search. Read-only."""
    buyer = (await buyer_of(sid))["buyer_id"]

    def _list() -> list[dict[str, Any]]:
        with db.connect() as conn:
            rows = conn.execute("SELECT session_id, transcript_json, created_at, updated_at FROM chat_sessions "
                                "WHERE buyer_id=? ORDER BY updated_at DESC LIMIT 50", (buyer,)).fetchall()
        out = []
        for r in rows:
            t = json.loads(r["transcript_json"] or "[]")
            asked = [str(e.get("text", ""))[:300] for e in t if e.get("type") == "user"]
            said = [str(e.get("text", ""))[:300] for e in t if e.get("type") == "assistant"]
            out.append({"session_id": r["session_id"], "created_at": r["created_at"], "updated_at": r["updated_at"],
                        "asked": asked[-20:], "said": said[-5:], "current": r["session_id"] == sid})
        return out
    return await run_in_threadpool(_list)


@router.get("/view/{sid}/order/{order_id}")
async def view_order(sid: str, order_id: str) -> dict[str, Any]:
    """Read-only view for the UI receipt (not audited: no side effects, no external calls)."""
    from app.orders.checkout import order_view
    buyer = (await buyer_of(sid))["buyer_id"]
    return await run_in_threadpool(order_view, order_id, buyer)


@router.get("/view/{sid}/order/{order_id}/journal")
async def view_order_journal(sid: str, order_id: str) -> dict[str, Any]:
    """The buyer's own evidence journal: what was agreed, at which amount, what was paid and returned."""
    from app.orders import journal
    buyer = (await buyer_of(sid))["buyer_id"]
    return await run_in_threadpool(journal.build, order_id, buyer)


@router.get("/view/{sid}/orders")
async def view_orders(sid: str) -> list[dict[str, Any]]:
    """Read-only list of this buyer's own orders."""
    from app.orders.checkout import order_view
    buyer = (await buyer_of(sid))["buyer_id"]

    def _list() -> list[dict[str, Any]]:
        with db.connect() as conn:
            ids = [r[0] for r in conn.execute(
                "SELECT order_id FROM orders WHERE buyer_id=? ORDER BY created_at DESC LIMIT 30", (buyer,))]
        return [order_view(i, buyer) for i in ids]
    return await run_in_threadpool(_list)


@router.get("/view/{sid}/watches")
async def view_watches(sid: str) -> list[dict[str, Any]]:
    """This buyer's поручения (polled by the page to show «куплено» / «цена подошла»)."""
    from app.orders import watch
    buyer = (await buyer_of(sid))["buyer_id"]
    return await run_in_threadpool(watch.list_for, buyer)


@router.post("/manual/{sid}/{name}", dependencies=[Depends(rate_limited("manual_tool"))])
async def manual_tool(sid: str, name: str, body: ToolIn) -> dict[str, Any]:
    """Manual tool console (NO AI): same tools, same checks, buyer = this session."""
    from app.mcp import tools
    s = await buyer_of(sid)
    return await run_in_threadpool(tools.run, name, body.arguments, s["buyer_id"], "ui", s.get("scope_shop"))


@router.post("/view/{sid}/tg-link", dependencies=[Depends(rate_limited("tg_link"))])
async def tg_link(sid: str) -> dict[str, Any]:
    """One-time link (15 min) that ties the buyer's Telegram chat to this buyer: notifications and the same account."""
    from app import tg
    if not tg.enabled():
        raise HTTPException(404, "Telegram не подключён")
    buyer = (await buyer_of(sid))["buyer_id"]
    return {"url": await run_in_threadpool(tg.link_url, buyer, sid),
            "linked": bool(await run_in_threadpool(tg.linked_chats, buyer))}
