"""Shop cabinet: a shop sees and decides only on its own orders, refunds and demand (X-Shop-Key)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app.api.deps import require_shop

router = APIRouter(prefix="/api/shop", tags=["shop cabinet"])


class DecisionIn(BaseModel):
    note: str = Field(default="", max_length=250)


@router.get("/me")
async def shop_me(sid: str = Depends(require_shop)) -> dict[str, Any]:
    from app.merchants import cabinet
    return await run_in_threadpool(cabinet.overview, sid)


@router.get("/orders")
async def shop_orders(sid: str = Depends(require_shop)) -> list[dict[str, Any]]:
    from app.merchants import cabinet
    return await run_in_threadpool(cabinet.orders, sid)


@router.get("/orders/{order_id}/journal")
async def shop_order_journal(order_id: str, sid: str = Depends(require_shop)) -> dict[str, Any]:
    """Evidence journal of this shop's own order: timeline plus self-checks of amounts (a foreign order is a 404)."""
    from app.orders import journal
    return await run_in_threadpool(journal.build, order_id, None, sid)


@router.get("/refunds")
async def shop_refunds(sid: str = Depends(require_shop)) -> list[dict[str, Any]]:
    from app.merchants import cabinet
    return await run_in_threadpool(cabinet.refunds, sid)


@router.get("/demand")
async def shop_demand(sid: str = Depends(require_shop)) -> list[dict[str, Any]]:
    from app.merchants import cabinet
    return await run_in_threadpool(cabinet.demand, sid)


class PlanIn(BaseModel):
    plan: str = Field(max_length=20)
    period: str = Field(default="month", max_length=10)


@router.get("/subscription")
async def shop_subscription(sid: str = Depends(require_shop)) -> dict[str, Any]:
    from app.merchants import billing
    return await run_in_threadpool(billing.status, sid)


@router.post("/subscription/checkout")
async def shop_subscription_checkout(body: PlanIn, sid: str = Depends(require_shop)) -> dict[str, Any]:
    from app.merchants import billing
    return await run_in_threadpool(billing.checkout, sid, body.plan, body.period)


@router.get("/widget")
async def shop_widget(sid: str = Depends(require_shop)) -> dict[str, Any]:
    from app.config import get_settings
    from app.merchants import cabinet
    base = get_settings().public_base_url.rstrip("/")
    return await run_in_threadpool(lambda: cabinet.widget_stats(sid) | {
        "snippet": f'<script src="{base}/widget.js" data-shop="{sid}" async></script>', "preview_url": f"{base}/?shop={sid}&embed=1"})


@router.get("/health")
async def shop_health(sid: str = Depends(require_shop)) -> dict[str, Any]:
    """Feed quality and AI visibility of this shop (computed, no LLM): score with its formula, fixes, search presence."""
    from app.catalog import health
    return await run_in_threadpool(health.report, sid)


@router.post("/refunds/{rid}/{decision}")
async def shop_refund_decide(rid: int, decision: str, body: DecisionIn, sid: str = Depends(require_shop)) -> dict[str, Any]:
    from app.merchants import cabinet
    from app.payments import refunds
    if await run_in_threadpool(cabinet.refund_shop, rid) != sid:
        raise HTTPException(404, "Заявка не найдена")  # never reveal or touch another shop's refunds
    who = f"shop:{sid}"
    if decision == "approve":
        return await run_in_threadpool(refunds.approve, rid, who)
    if decision == "reject":
        return await run_in_threadpool(refunds.reject, rid, who, body.note)
    raise HTTPException(400, "approve или reject")


class MethodsIn(BaseModel):
    methods: list[str] = Field(min_length=1, max_length=5)


@router.get("/payment-methods")
async def shop_payment_methods(sid: str = Depends(require_shop)) -> dict[str, Any]:
    from app.merchants import registry
    shop = await run_in_threadpool(registry.get_shop, sid)
    return {"methods": registry.payment_methods(shop), "all": registry.METHOD_NAMES, "mode": shop["payment_mode"],
            "choose_on_site": shop["payment_mode"] == "yookassa_api"}


@router.post("/payment-methods")
async def shop_payment_methods_set(body: MethodsIn, sid: str = Depends(require_shop)) -> dict[str, Any]:
    """The shop states which methods its YooKassa contract has (card, ЮMoney, SberPay, T-Pay, СБП): the buyer sees them
    before paying. YooKassa itself still decides; a method the contract lacks is rejected there."""
    from app.merchants import registry
    return {"methods": await run_in_threadpool(registry.set_payment_methods, sid, body.methods)}
