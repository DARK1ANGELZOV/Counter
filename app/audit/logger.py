"""Audit log: every external call and every policy decision.

Secrets and PII are masked before anything is written. `source` tells the UI
whether an entry is a REAL external call, the SIMULATOR, or a local TEST.
"""
from __future__ import annotations

import re
from typing import Any

from app.db import connect, dumps, now

_SECRET_KEYS = re.compile(r"(token|secret|authorization|password|api_key|key)$", re.I)
_CARD = re.compile(r"\b(\d{4})\d{6,9}(\d{4})\b")
_EMAIL = re.compile(r"([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+)")
_PHONE = re.compile(r"(\+?\d)[\d\- ()]{7,}(\d{2})")
_BEARER = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.I)

MAX_RESULT_CHARS = 4000


def mask_text(s: str) -> str:
    s = _BEARER.sub(r"\1***", s)
    s = _CARD.sub(r"\1******\2", s)
    s = _EMAIL.sub(r"\1***@\2", s)
    s = _PHONE.sub(r"\1***\2", s)
    return s


def mask(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: ("***" if _SECRET_KEYS.search(str(k)) else mask(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [mask(v) for v in obj]
    if isinstance(obj, str):
        return mask_text(obj)
    return obj


def log(
    *,
    kind: str,
    source: str,
    status: str,
    shop_id: str | None = None,
    actor: str | None = None,
    tool: str | None = None,
    args: Any = None,
    result: Any = None,
    duration_ms: int | None = None,
) -> None:
    res = dumps(mask(result)) if result is not None else None
    if res and len(res) > MAX_RESULT_CHARS:
        res = res[:MAX_RESULT_CHARS] + "…(truncated)"
    with connect() as conn:
        conn.execute(
            "INSERT INTO audit(ts,kind,source,shop_id,actor,tool,args_json,result_json,status,duration_ms)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (now(), kind, source, shop_id, actor, tool,
             dumps(mask(args)) if args is not None else None, res, status, duration_ms),
        )


def recent(after_id: int = 0, limit: int = 200) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM audit WHERE id > ? ORDER BY id DESC LIMIT ?", (after_id, limit)
        ).fetchall()
    return [dict(r) for r in reversed(rows)]
