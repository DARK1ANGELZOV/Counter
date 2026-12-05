"""Operator API (X-Admin-Token): connecting shops, refunds, holds, manual job runs. Every route requires the token."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app import db
from app.api.deps import require_admin

router = APIRouter(prefix="/api/admin", tags=["operator"], dependencies=[Depends(require_admin)])


class ShopIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    feed_url: str = Field(min_length=8, max_length=2000)
    payment_mode: str = "yookassa_mcp"
    mcp_token: str | None = Field(default=None, max_length=4000)
    gateway_id: str | None = Field(default=None, max_length=120)
    api_shop_id: str | None = Field(default=None, max_length=120)
    api_secret: str | None = Field(default=None, max_length=4000)
    pickup_address: str | None = Field(default=None, max_length=300)
    receipts: bool = False
    tax_system_code: int = 1
    vat_code: int = 1


class RefundRequestIn(BaseModel):
    items: list[dict[str, Any]] | None = None
    reason: str = Field(default="", max_length=250)


class RefundDecisionIn(BaseModel):
    note: str = Field(default="", max_length=250)


@router.post("/check")
async def admin_check() -> dict[str, Any]:
    return {"ok": True}


# ---- shops
@router.post("/shops")
async def connect_shop(body: ShopIn) -> dict[str, Any]:
    from app.merchants import cabinet, registry
    res = await run_in_threadpool(lambda: registry.connect_shop(**body.model_dump()))
    shop = res.get("shop") or res
    if shop.get("shop_id") and shop.get("status") == "active":
        res["merchant_key"] = await run_in_threadpool(cabinet.issue_key, shop["shop_id"])  # shown once
    return res


@router.post("/shops/{shop_id}/merchant-key")
async def admin_merchant_key(shop_id: str) -> dict[str, Any]:
    from app.merchants import cabinet
    return {"shop_id": shop_id, "merchant_key": await run_in_threadpool(cabinet.issue_key, shop_id),
            "note": "Ключ показан один раз; хранится только его хэш. Новый ключ отменяет старый."}


@router.post("/shops/{shop_id}/verify")
async def verify_shop(shop_id: str) -> dict[str, Any]:
    from app.merchants import verify
    return await run_in_threadpool(verify.run_checks, shop_id)


@router.post("/shops/{shop_id}/reimport")
async def reimport(shop_id: str) -> dict[str, Any]:
    from app.merchants import registry
    return {"offers": await run_in_threadpool(registry.reimport, shop_id)}


@router.post("/shops/{shop_id}/disable")
async def disable(shop_id: str) -> dict[str, Any]:
    from app.merchants import registry
    await run_in_threadpool(registry.disable_shop, shop_id)
    return {"ok": True}


# ---- orders and refunds
@router.get("/orders")
async def admin_orders() -> list[dict[str, Any]]:
    """Paid orders that can be refunded (the operator's «Возвраты» screen)."""
    from app.orders.checkout import order_view

    def _list() -> list[dict[str, Any]]:
        with db.connect() as conn:
            ids = [r[0] for r in conn.execute("SELECT order_id FROM orders WHERE status IN "
                                              "('paid','partially_refunded','refunded') ORDER BY updated_at DESC LIMIT 40")]
        return [order_view(i, None) for i in ids]
    return await run_in_threadpool(_list)


@router.post("/orders/{order_id}/refunds")
async def admin_refund_create(order_id: str, body: RefundRequestIn) -> dict[str, Any]:
    """Operator-initiated return (e.g. the shop cancels part of an order): request + approve in one step."""
    from app.payments import refunds

    def _do() -> dict[str, Any]:
        r = refunds.request(order_id, None, body.items, body.reason or "Возврат по решению магазина")
        return refunds.approve(r["id"], "operator")
    return await run_in_threadpool(_do)


@router.post("/orders/{order_id}/release_hold")
async def release_hold(order_id: str) -> dict[str, Any]:
    from app.payments import service
    return await run_in_threadpool(service.release_hold, order_id, "operator")


@router.get("/refunds")
async def admin_refunds(status: str | None = None) -> list[dict[str, Any]]:
    from app.payments import refunds
    return await run_in_threadpool(refunds.list_all, status)


@router.post("/refunds/{rid}/approve")
async def admin_refund_approve(rid: int) -> dict[str, Any]:
    from app.payments import refunds
    return await run_in_threadpool(refunds.approve, rid, "operator")


@router.post("/refunds/{rid}/reject")
async def admin_refund_reject(rid: int, body: RefundDecisionIn) -> dict[str, Any]:
    from app.payments import refunds
    return await run_in_threadpool(refunds.reject, rid, "operator", body.note)


@router.post("/refunds/{rid}/refresh")
async def admin_refund_refresh(rid: int) -> dict[str, Any]:
    from app.payments import refunds
    return await run_in_threadpool(refunds.refresh, rid)


@router.get("/refunds/{rid}/receipts")
async def admin_refund_receipts(rid: int) -> dict[str, Any]:
    from app.payments import refunds
    return await run_in_threadpool(refunds.refund_receipts, rid)


# ---- jobs
@router.post("/watches/run")
async def admin_watches_run() -> dict[str, Any]:
    from app.orders import watch
    return await run_in_threadpool(watch.check_all)
