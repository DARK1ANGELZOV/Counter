"""Saving YooKassa MCP calls (each account has a limited quota) without losing correctness.

1. One MCP session for many calls: `initialize` + `notifications/initialized` once per ~10 min instead of before every
   call (3 HTTP requests → 1). A stateless server (no Mcp-Session-Id) is remembered as such and called directly.
2. Read cache: a payment / refund / invoice in a final status never changes, so it is not asked again. A non-final
   status is never reused.
   Writes (create_*) are never cached or retried.
3. Counters show what was saved: /api/economy and the team page.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import threading
import time
from typing import Any

from app.db import connect, now

SESSION_TTL_S = 600
STATELESS = "-stateless-"  # the server gave no session id: calls work without initialize
PENDING_TTL_S = 0.0  # a non-final status is never reused: right after payment the buyer must see it at once
FINAL_TTL_S = 24 * 3600.0
FINAL = {"succeeded", "canceled"}
CACHEABLE = {"get_payment", "get_refund", "get_invoice", "get_receipts"}

_lock = threading.Lock()
_sessions: dict[str, tuple[str, float]] = {}
_cache: dict[str, tuple[float, dict[str, Any]]] = {}


def _key(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:32]


# ---------------------------------------------------------------- sessions
def session_get(url: str, token: str) -> str | None:
    with _lock:
        hit = _sessions.get(_key(url, token))
    if hit and time.monotonic() - hit[1] < SESSION_TTL_S:
        return hit[0]
    return None


def session_put(url: str, token: str, sid: str | None) -> None:
    with _lock:
        if sid:
            _sessions[_key(url, token)] = (sid, time.monotonic())
        else:
            _sessions.pop(_key(url, token), None)


# ---------------------------------------------------------------- read cache
def _ttl(tool: str, result: dict[str, Any]) -> float:
    if tool == "get_receipts":
        items = result.get("items") or []
        return FINAL_TTL_S if items and all(i.get("status") in FINAL for i in items) else PENDING_TTL_S
    return FINAL_TTL_S if result.get("status") in FINAL else PENDING_TTL_S


def cache_get(shop_id: str, tool: str, args: dict[str, Any]) -> dict[str, Any] | None:
    if tool not in CACHEABLE:
        return None
    k = _key(shop_id, tool, args)
    with _lock:
        hit = _cache.get(k)
    if hit and hit[0] > time.monotonic():
        count(shop_id, cache_hits=1)
        return json.loads(json.dumps(hit[1]))  # a copy: callers may mutate
    return None


def cache_put(shop_id: str, tool: str, args: dict[str, Any], result: dict[str, Any]) -> None:
    if tool not in CACHEABLE or _ttl(tool, result) <= 0:
        return
    with _lock:
        if len(_cache) > 5000:
            t = time.monotonic()
            for k in [k for k, (exp, _) in _cache.items() if exp < t]:
                _cache.pop(k, None)
        _cache[_key(shop_id, tool, args)] = (time.monotonic() + _ttl(tool, result), json.loads(json.dumps(result)))


# ---------------------------------------------------------------- counters
def count(shop_id: str, tool_calls: int = 0, http_requests: int = 0, cache_hits: int = 0, sessions_reused: int = 0) -> None:
    day = time.strftime("%Y-%m-%d", time.gmtime())
    sql = ("INSERT INTO mcp_economy(day,shop_id,tool_calls,http_requests,cache_hits,sessions_reused,updated_at) "
           "VALUES (?,?,?,?,?,?,?) ON CONFLICT(day,shop_id) DO UPDATE SET tool_calls=tool_calls+excluded.tool_calls,"
           " http_requests=http_requests+excluded.http_requests, cache_hits=cache_hits+excluded.cache_hits,"
           " sessions_reused=sessions_reused+excluded.sessions_reused, updated_at=excluded.updated_at")
    with contextlib.suppress(Exception), connect() as conn:  # counters must never break a payment
        conn.execute(sql, (day, shop_id, tool_calls, http_requests, cache_hits, sessions_reused, now()))


def stats(days: int = 30) -> dict[str, Any]:
    with connect() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT day, SUM(tool_calls) tool_calls, SUM(http_requests) http_requests, SUM(cache_hits) cache_hits,"
            " SUM(sessions_reused) sessions_reused FROM mcp_economy GROUP BY day ORDER BY day DESC LIMIT ?", (days,))]
    tot: dict[str, Any] = {k: sum(int(r[k] or 0) for r in rows) for k in ("tool_calls", "http_requests", "cache_hits", "sessions_reused")}
    asked = tot["tool_calls"] + tot["cache_hits"]           # what the product asked for
    naive = asked * 3                                        # before: initialize + initialized + call, no cache
    tot["naive_http_requests"] = naive
    tot["saved_http_requests"] = max(0, naive - tot["http_requests"])
    tot["saved_pct"] = round(100 * tot["saved_http_requests"] / naive, 1) if naive else None
    tot["cache_hit_pct"] = round(100 * tot["cache_hits"] / asked, 1) if asked else None
    return {"total": tot, "days": rows,
            "note": "«Без экономии» = каждый запрос продукта как 3 HTTP-запроса к MCP ЮKassa (initialize, initialized, "
                    "tools/call) без кэша — так шлюз работал до 05.12.2026. Счёт идёт с момента включения."}
