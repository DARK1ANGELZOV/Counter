"""«Подбор для вас»: personal recommendations for the page and the browser extension."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app.api.deps import buyer_of, rate_limited

router = APIRouter(prefix="/api", tags=["recommendations"])


class SeenIn(BaseModel):
    """A product seen on another site. No page address and no site name by contract; it is used for this answer and not stored."""
    model_config = {"extra": "forbid"}

    name: str = Field(min_length=3, max_length=300)
    price: float = Field(gt=0, le=10_000_000)
    ts: float = Field(default=0, ge=0)          # seconds


class RefIn(BaseModel):
    model_config = {"extra": "forbid"}

    shop_id: str = Field(max_length=80)
    offer_id: str = Field(max_length=120)


class RecsIn(BaseModel):
    model_config = {"extra": "forbid"}

    ext: list[SeenIn] = Field(default_factory=list, max_length=20)
    cart: list[RefIn] = Field(default_factory=list, max_length=50)
    focus: RefIn | None = None
    limit: int = Field(default=12, ge=1, le=12)


class ExtRecsIn(BaseModel):
    model_config = {"extra": "forbid"}

    items: list[SeenIn] = Field(min_length=1, max_length=20)


@router.post("/recs/{sid}", dependencies=[Depends(rate_limited("recs"))])
async def recs(sid: str, body: RecsIn) -> dict[str, Any]:
    from app.recs import engine
    s = await buyer_of(sid)
    return await run_in_threadpool(lambda: engine.recommend(
        s["buyer_id"], shop_id=s.get("scope_shop"), ext=[x.model_dump() for x in body.ext], cart=[(c.shop_id, c.offer_id) for c in body.cart],
        focus=(body.focus.shop_id, body.focus.offer_id) if body.focus else None, limit=body.limit))


@router.post("/ext/recs", dependencies=[Depends(rate_limited("ext_check"))])
async def ext_recs(body: ExtRecsIn) -> dict[str, Any]:
    """The extension popup, on the buyer's click: what fits the products they looked at. Anonymous, nothing is stored but the count."""
    from app.analytics import events as ev
    from app.recs import engine
    res = await run_in_threadpool(lambda: engine.recommend(None, ext=[x.model_dump() for x in body.items], limit=4))
    await run_in_threadpool(lambda: ev.track("ext_recs_shown", channel="extension", n=len(res["for_you"])))
    return {"for_you": res["for_you"]}
