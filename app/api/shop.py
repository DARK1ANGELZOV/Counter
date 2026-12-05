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


@router.get("/refunds")
async def shop_refunds(sid: str = Depends(require_shop)) -> list[dict[str, Any]]:
    from app.merchants import cabinet
    return await run_in_threadpool(cabinet.refunds, sid)


@router.get("/demand")
async def shop_demand(sid: str = Depends(require_shop)) -> list[dict[str, Any]]:
    from app.merchants import cabinet
    return await run_in_threadpool(cabinet.demand, sid)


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
