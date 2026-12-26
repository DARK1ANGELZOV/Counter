"""Product analytics: events of the buyer journey, shop onboarding and experiments.

No PII in props: queries are kept (product search text), addresses/contacts are not.
"""
from __future__ import annotations

import json
from contextvars import ContextVar
from typing import Any

from app.db import connect, dumps, now

CLIENT_EVENTS = {
    "session_started", "offer_viewed", "cart_added", "cart_removed", "payment_page_opened",
    "csat_submitted", "relevance_rated", "compare_opened", "experiment_task_started",
    "suggestion_clicked", "ext_opened_prilavok", "search_mode_changed",
    "voice_wake", "voice_enabled", "voice_reply_played", "widget_opened",
    "menu_opened", "dialog_new", "dialog_opened", "login_started", "tg_link_opened", "card_save_consent", "ext_add_to_cart",
    "reorder", "plan_to_cart", "pc_to_cart", "watch_created", "watch_fired_seen", "rec_shown", "rec_clicked", "rec_cart_added", "rec_hidden",
}
# Automated checks (make verify) send "X-Prilavok-Test: 1": their events and sessions are labelled
# as service traffic and never count in product metrics.
TEST_TRAFFIC: ContextVar[bool] = ContextVar("prilavok_test_traffic", default=False)
_FORBIDDEN_PROPS = {"address", "phone", "email", "name_full", "token", "card"}


def session_of(buyer_id: str | None) -> str | None:
    if not buyer_id:
        return None
    if buyer_id.startswith("web:"):
        return buyer_id[4:]
    return buyer_id


def channel_of(channel: str, buyer_id: str) -> str:
    if channel == "agent":
        return "web_agent"
    if channel in ("manual", "ui"):
        return "web_ui"
    if channel == "mcp":
        parts = buyer_id.split(":")
        return f"mcp:{parts[1]}" if len(parts) > 1 else "mcp"
    return channel


def _experiment_task(session_id: str | None) -> int | None:
    if not session_id:
        return None
    with connect() as conn:
        r = conn.execute("SELECT experiment_task_id FROM chat_sessions WHERE session_id=?", (session_id,)).fetchone()
    return r[0] if r else None


def track(name: str, *, buyer_id: str | None = None, session_id: str | None = None, channel: str | None = None,
          shop_id: str | None = None, order_id: str | None = None, **props: Any) -> None:
    sid = session_id or session_of(buyer_id)
    if TEST_TRAFFIC.get() and not (buyer_id or "").startswith(("bench:", "verify:", "rt:")):
        buyer_id = f"bench:e2e:{buyer_id or ''}"
    clean = {k: v for k, v in props.items() if k not in _FORBIDDEN_PROPS}
    with connect() as conn:
        conn.execute(
            "INSERT INTO events(ts,name,session_id,buyer_id,channel,shop_id,order_id,experiment_task_id,props_json)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (now(), name, sid, buyer_id, channel, shop_id, order_id, _experiment_task(sid), dumps(clean)),
        )


def seconds_since_session_start(session_id: str | None) -> float | None:
    if not session_id:
        return None
    with connect() as conn:
        r = conn.execute("SELECT MIN(ts) FROM events WHERE session_id=?", (session_id,)).fetchone()
    return round(now() - r[0], 2) if r and r[0] else None


def recent(limit: int = 100) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["props"] = json.loads(d.pop("props_json") or "{}")
        out.append(d)
    return out
