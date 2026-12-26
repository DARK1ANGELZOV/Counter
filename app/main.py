"""Прилавок web app: assembles the HTTP API, the pages, the public MCP endpoint and the background worker.

Routes live in app/api/* by domain; business logic lives in the domain packages (catalog, orders, payments,
merchants, agents). This module only wires them together.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from typing import Any

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app import __version__, db, worker
from app.analytics import events as ev
from app.api import (
    admin,
    analytics,
    auth,
    buyer,
    extension,
    health,
    pages,
    public,
    recs,
    shop,
    simulator,
    voice,
    webhooks,
)
from app.catalog import importer
from app.config import get_settings
from app.errors import PrilavokError
from app.mcp.merchant_server import BearerGuard, build_app
from app.observability import RequestContextMiddleware, setup_logging
from app.paths import MEDIA, STATIC, VERIFY_SCREENS, VOICE_ASSETS

log = logging.getLogger("prilavok")
mcp_app = build_app()


@contextlib.asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    s = get_settings()
    setup_logging(s.log_level)
    if s.is_production and (problems := s.problems()):
        raise RuntimeError("Небезопасная конфигурация production: " + "; ".join(problems))
    version = await run_in_threadpool(db.init_db)
    importer.ALLOWED_INTERNAL_HOSTS.add(s.public_base_url.split("://", 1)[-1].split("/")[0].split(":")[0])
    from app import tg
    if tg.enabled():
        try:
            await run_in_threadpool(tg.setup)
        except Exception:  # the shop works without the bot; the failure is visible in logs and /readyz
            log.exception("telegram setup failed")
    from app.orders import watch
    task = asyncio.create_task(worker.loop(watch.WATCH_INTERVAL_S)) if s.worker_enabled else None
    log.info("started", extra={"fields": {"version": __version__, "env": s.environment, "schema": version,
                                          "worker": s.worker_enabled}})
    try:
        async with mcp_app.router.lifespan_context(mcp_app):
            yield
    finally:
        if task:
            task.cancel()
        log.info("stopped")


def create_app() -> FastAPI:
    app = FastAPI(title="Прилавок", version=__version__, lifespan=lifespan, docs_url="/api/docs",
                  openapi_url="/api/openapi.json", redoc_url=None)

    @app.middleware("http")
    async def _test_traffic(request: Request, call_next: Any) -> Any:
        """Automated checks mark their requests; their data is kept out of product metrics."""
        if request.headers.get("x-prilavok-test") != "1":
            return await call_next(request)
        token = ev.TEST_TRAFFIC.set(True)
        try:
            return await call_next(request)
        finally:
            ev.TEST_TRAFFIC.reset(token)

    app.add_middleware(RequestContextMiddleware)  # outermost: request id + access log for every request

    @app.exception_handler(PrilavokError)
    async def _domain_error(_: Request, e: PrilavokError) -> JSONResponse:
        return JSONResponse({"ok": False, "error": e.to_dict()}, status_code=e.http_status)

    for r in (health.router, pages.router, public.router, buyer.router, analytics.router, shop.router, admin.router,
              webhooks.router, simulator.router, extension.router, voice.router, auth.router, recs.router):
        app.include_router(r)

    VERIFY_SCREENS.mkdir(parents=True, exist_ok=True)
    VOICE_ASSETS.mkdir(exist_ok=True)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    app.mount("/verify-assets", StaticFiles(directory=VERIFY_SCREENS), name="verify-assets")
    app.mount("/voice-assets", StaticFiles(directory=VOICE_ASSETS), name="voice-assets")
    if MEDIA.is_dir():  # read-only for the service; absent on a fresh install: the page then shows no player
        app.mount("/media", StaticFiles(directory=MEDIA), name="media")
    # Public MCP endpoint (/mcp): everything not matched above goes to the MCP app behind the client-key guard.
    app.mount("/", BearerGuard(mcp_app))
    return app


app = create_app()
