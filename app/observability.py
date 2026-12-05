"""Logs and request tracing.

* One JSON object per line on stdout (journald / docker collect it).
* Every request gets an id (`X-Request-ID`, taken from the client if sane, otherwise generated), returned in
  the response and attached to every log line written while the request is handled.
* The access log records the ROUTE TEMPLATE (`/api/chat/{sid}`), never the raw path: session ids in paths
  are the buyer's bearer secret and must not land in logs. Query strings are not logged either.
"""
from __future__ import annotations

import contextvars
import json
import logging
import re
import sys
import time
import uuid
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

REQUEST_ID: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id", default=None)
_RID_OK = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
log = logging.getLogger("prilavok")
access = logging.getLogger("prilavok.access")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out: dict[str, Any] = {"ts": round(record.created, 3), "level": record.levelname.lower(),
                               "logger": record.name, "msg": record.getMessage()}
        rid = REQUEST_ID.get()
        if rid:
            out["request_id"] = rid
        for k, v in getattr(record, "fields", {}).items():
            out[k] = v
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, ensure_ascii=False, default=str)


def setup_logging(level: str = "INFO") -> None:
    root = logging.getLogger()
    if any(isinstance(h.formatter, JsonFormatter) for h in root.handlers):
        return
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(JsonFormatter())
    root.handlers[:] = [h]
    root.setLevel(level.upper())
    # uvicorn's own access log prints raw paths (with session ids): ours replaces it.
    logging.getLogger("uvicorn.access").disabled = True
    for noisy in ("httpx", "httpcore", "mcp"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


_MOUNTS = ("/static/", "/voice-assets/", "/verify-assets/")


def _route_of(scope: Scope) -> str:
    """The matched route template (FastAPI puts the route into the scope); raw paths only for static mounts."""
    tpl = getattr(scope.get("route"), "path", None)
    if tpl:
        return str(tpl)
    path = str(scope.get("path", ""))
    for m in _MOUNTS:
        if path.startswith(m):
            return m + "*"
    return path if len(path) <= 64 and "/" not in path[1:] else "/" + path[1:].split("/", 1)[0] + "/…"


class RequestContextMiddleware:
    """Pure ASGI (does not buffer streaming responses such as MCP's)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        hdr = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        rid = hdr.get("x-request-id", "")
        rid = rid if _RID_OK.match(rid) else uuid.uuid4().hex[:16]
        token = REQUEST_ID.set(rid)
        t0 = time.perf_counter()
        status = [500]

        async def _send(m: Message) -> None:
            if m["type"] == "http.response.start":
                status[0] = m["status"]
                m.setdefault("headers", [])
                m["headers"] = [*m["headers"], (b"x-request-id", rid.encode())]
            await send(m)

        try:
            await self.app(scope, receive, _send)
        except Exception:
            log.exception("unhandled error", extra={"fields": {"route": _route_of(scope)}})
            raise
        finally:
            ms = round((time.perf_counter() - t0) * 1000, 1)
            route = _route_of(scope)
            if not route.startswith(_MOUNTS) or status[0] >= 400:
                access.info("request", extra={"fields": {"method": scope.get("method"), "route": route,
                                                         "status": status[0], "ms": ms}})
            REQUEST_ID.reset(token)
