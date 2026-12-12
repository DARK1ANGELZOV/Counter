"""Buyer sign-in with VK ID / Yandex ID (see app/auth/oauth.py). The session id stays the buyer's bearer secret:
the callback hands it back in the URL fragment (#login=…), which browsers never send to a server or a log."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from app.api.deps import buyer_of, rate_limited
from app.auth import oauth
from app.errors import PrilavokError

router = APIRouter(tags=["auth"])


class StartIn(BaseModel):
    session_id: str = Field(min_length=3, max_length=40)


@router.get("/api/auth/providers")
async def providers() -> dict[str, Any]:
    return {"providers": oauth.configured()}


@router.post("/api/auth/{provider}/start", dependencies=[Depends(rate_limited("auth"))])
async def start(provider: str, body: StartIn) -> dict[str, Any]:
    await buyer_of(body.session_id)   # only the owner of the session can link an account to it
    return {"url": await run_in_threadpool(oauth.start, provider, body.session_id)}


@router.get("/auth/{provider}/callback", include_in_schema=False)
async def callback(provider: str, code: str | None = None, state: str | None = None, device_id: str | None = None,
                   error: str | None = None) -> RedirectResponse:
    if error or not code or not state:
        return RedirectResponse("/#login_error=" + ("cancelled" if error else "bad_request"), status_code=302)
    try:
        r = await run_in_threadpool(oauth.finish, provider, code, state, device_id)
    except PrilavokError as e:
        from urllib.parse import quote
        return RedirectResponse("/#login_error=" + quote(str(e)[:160]), status_code=302)
    return RedirectResponse(f"/#login={r['session_id']}&via={provider}&linked={r['linked']}", status_code=302)


@router.get("/api/auth/{sid}/me")
async def me(sid: str) -> dict[str, Any]:
    s = await buyer_of(sid)
    return {"accounts": await run_in_threadpool(oauth.accounts, s["buyer_id"]), "providers": oauth.configured()}


@router.post("/api/auth/{sid}/unlink/{provider}")
async def unlink(sid: str, provider: str) -> dict[str, Any]:
    s = await buyer_of(sid)
    return {"removed": await run_in_threadpool(oauth.unlink, s["buyer_id"], provider)}
