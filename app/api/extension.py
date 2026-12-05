"""Browser extension: «а в Прилавке дешевле?» for a product seen on another site."""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app.api.deps import rate_limited

router = APIRouter(prefix="/api/ext", tags=["extension"])


class ExtCheckIn(BaseModel):
    model_config = {"extra": "forbid"}  # the page URL / site are not part of the contract: nothing about browsing is stored

    name: str = Field(min_length=3, max_length=300)
    price: float = Field(gt=0, le=10_000_000)
    currency: str = Field(default="RUB", max_length=8)


@router.post("/check", dependencies=[Depends(rate_limited("ext_check"))])
async def ext_check(body: ExtCheckIn) -> dict[str, Any]:
    from app.analytics import events as ev
    from app.catalog import match
    res = await run_in_threadpool(match.check, body.name, Decimal(str(body.price)).quantize(Decimal("0.01")),
                                  body.currency.upper())
    v = res.get("verdict") or {}
    await run_in_threadpool(lambda: ev.track("ext_price_checked", channel="extension", level=res["level"],
                                             verdict=v.get("code"), saving=v.get("saving"), kind=res.get("kind")))
    return res
