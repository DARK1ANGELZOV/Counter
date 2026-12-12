"""Read-only product data for the public pages («Для команды», «Магазинам», /verify).

Aggregates and technical journals are public, personal data is not: the audit log and the event stream are
returned as a redacted projection (what happened and when, without arguments, results, buyer or order ids).
The full records need the operator's X-Admin-Token.
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from app import db
from app.api.deps import admin_ok, require_admin
from app.config import get_settings
from app.paths import FEEDS, RESULTS

router = APIRouter(prefix="/api", tags=["public"])

AUDIT_PUBLIC_FIELDS = ("id", "ts", "kind", "source", "tool", "status", "duration_ms")
EVENT_PUBLIC_FIELDS = ("id", "ts", "name", "channel", "shop_id")


def _project(rows: list[dict[str, Any]], fields: tuple[str, ...]) -> list[dict[str, Any]]:
    return [{k: r.get(k) for k in fields} for r in rows]


@router.get("/state")
async def state() -> dict[str, Any]:
    from app.agents import buyer_agent
    from app.api.voice import voice_up
    from app.mcp import tools
    from app.merchants import registry
    s = get_settings()
    return {
        "shops": await run_in_threadpool(registry.list_shops),
        "llm": {"available": buyer_agent.llm_available(), "model": buyer_agent.model_name(),
                "provider": buyer_agent.provider()},
        "simulator_allowed": s.allow_simulator,
        "mcp_endpoint": s.public_base_url.rstrip("/") + "/mcp",
        "tools": [{"name": n, "description": d} for n, (_, _, d) in tools.TOOLS.items()],
        "demo_feeds": sorted(p.name for p in FEEDS.glob("*.yml")),
        "voice": {"available": await run_in_threadpool(voice_up)},
    }


@router.get("/plans")
async def plans() -> dict[str, Any]:
    """Subscription plans for shops (public price list)."""
    from app.merchants import billing
    return billing.plans_public()


@router.get("/widget/{shop_id}")
async def widget_info(shop_id: str) -> dict[str, Any]:
    """What the shop's widget shows before the first message: name, size of the catalog and its main categories."""
    from app.merchants import registry

    def _info() -> dict[str, Any]:
        shop = registry.get_shop(shop_id)
        if shop["status"] != "active":
            raise HTTPException(404, "Магазин не найден")
        with db.connect() as conn:
            cats = conn.execute("SELECT category, COUNT(*) c FROM offers WHERE shop_id=? AND COALESCE(category,'')<>'' "
                                "GROUP BY category ORDER BY c DESC LIMIT 6", (shop_id,)).fetchall()
            n = conn.execute("SELECT COUNT(*) FROM offers WHERE shop_id=?", (shop_id,)).fetchone()[0]
        return {"shop_id": shop_id, "name": shop["name"], "offers": n, "categories": [r["category"] for r in cats],
                "demo_payment": shop["payment_mode"] == "simulator"}
    try:
        return await run_in_threadpool(_info)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(404, "Магазин не найден") from e


@router.get("/economy")
async def economy() -> dict[str, Any]:
    """Measured savings: YooKassa MCP requests (counters) and agent tokens (bench/token_economy.py)."""
    from app.payments import mcp_economy
    f = RESULTS / "token_economy.json"
    return {"mcp": await run_in_threadpool(mcp_economy.stats),
            "tokens": json.loads(f.read_text(encoding="utf-8")) if f.exists() else None}


@router.get("/verification")
async def verification() -> Response:
    """Latest `make verify` protocol (produced by bench/verify_all.py)."""
    path = RESULTS / "verification.json"
    if not path.exists():
        raise HTTPException(404, "Проверка ещё не запускалась: make verify")
    return Response(path.read_bytes(), media_type="application/json", headers={"Cache-Control": "no-cache"})


@router.get("/bench")
async def bench() -> dict[str, Any]:
    def _latest() -> dict[str, Any]:
        with db.connect() as conn:
            rows = conn.execute("SELECT kind, ts, summary_json FROM bench_runs WHERE id IN "
                                "(SELECT MAX(id) FROM bench_runs GROUP BY kind)").fetchall()
        return {r["kind"]: {"ts": r["ts"], **json.loads(r["summary_json"])} for r in rows}
    return await run_in_threadpool(_latest)


@router.get("/metrics")
async def metrics() -> dict[str, Any]:
    from app.analytics import metrics as m
    return await run_in_threadpool(m.compute)


@router.get("/audit")
async def audit_log(after: int = 0, x_admin_token: str | None = Header(default=None)) -> list[dict[str, Any]]:
    from app.audit import logger as audit
    rows = await run_in_threadpool(audit.recent, after)
    return rows if admin_ok(x_admin_token) else _project(rows, AUDIT_PUBLIC_FIELDS)


@router.get("/events/recent")
async def events_recent(x_admin_token: str | None = Header(default=None)) -> list[dict[str, Any]]:
    from app.analytics import events as ev
    rows = await run_in_threadpool(ev.recent, 150)
    return rows if admin_ok(x_admin_token) else _project(rows, EVENT_PUBLIC_FIELDS)


@router.get("/orders", dependencies=[Depends(require_admin)])
async def orders() -> list[dict[str, Any]]:
    """All buyers' orders (payment links, addresses): operator only."""
    from app.payments import service
    return await run_in_threadpool(service.list_orders)
