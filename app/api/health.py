"""Health endpoints.

* /healthz — liveness: the process answers. Used by the process supervisor; never touches dependencies.
* /readyz  — readiness: the database answers and has the expected schema, the background worker is alive.
  Returns 503 with the failing checks, so an uptime monitor or the deploy script can act on it.
  Optional dependencies (LLM, voice, Telegram) are reported but do not fail readiness: the product
  degrades gracefully without them.
"""
from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from app import db, worker
from app.config import get_settings

router = APIRouter(include_in_schema=False)
STARTED_AT = time.time()


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


def _db_check() -> dict[str, Any]:
    t0 = time.perf_counter()
    with db.connect() as conn:
        conn.execute("SELECT 1").fetchone()
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    return {"ok": version == db.SCHEMA_VERSION, "schema_version": version, "expected": db.SCHEMA_VERSION,
            "ms": round((time.perf_counter() - t0) * 1000, 1)}


@router.get("/readyz")
async def readyz() -> JSONResponse:
    from app.agents import buyer_agent
    from app.api.voice import voice_up
    checks: dict[str, Any] = {}
    try:
        checks["database"] = await run_in_threadpool(_db_check)
    except Exception as e:  # report, do not raise: the monitor needs the body
        checks["database"] = {"ok": False, "error": type(e).__name__}
    st = worker.STATE
    if get_settings().worker_enabled:
        checks["worker"] = {"ok": st.healthy(), "ticks": st.ticks, "failures": st.failures,
                            "last_tick_age_s": round(time.time() - st.last_tick_at, 1) if st.last_tick_at else None}
    else:  # this process serves HTTP only; another process of the deployment runs the jobs
        checks["worker"] = {"ok": True, "disabled": True}
    ready = all(c["ok"] for c in checks.values())
    optional = {"llm": buyer_agent.llm_available(), "voice": await run_in_threadpool(voice_up),
                "telegram": bool(get_settings().telegram_bot_token)}
    return JSONResponse({"status": "ready" if ready else "not_ready", "version": get_settings().app_version,
                         "uptime_s": round(time.time() - STARTED_AT), "checks": checks, "optional": optional},
                        status_code=200 if ready else 503)
