"""Autonomous reconciliation with YooKassa: the worker settles open payments and refunds without a person.

Why it is needed: a webhook can be lost or arrive late (the shop sets its URL in the YooKassa cabinet), the
buyer can close the tab while the page polls `get_payment`, and a timeout leaves an attempt `unknown` until
someone retries. Each tick the worker re-reads the oldest open items through the same code paths a buyer
would trigger (`payment_finish`, `reconcile_attempt`, `refunds.refresh`/`reconcile`), so every money rule
applies unchanged: the amount and trace token are checked, nothing is ever created, only read.

Bounded, because MCP calls are a shared budget: at most MAX_PER_TICK reads per tick, and an item is re-checked
after a third of its age (at least RECHECK_S, at most MAX_RECHECK_S): a fresh payment every few minutes, a day-old
one every few hours. Payments older than MAX_AGE_S are left to the operator.
"""
from __future__ import annotations

import logging
from typing import Any

from app.audit import logger as audit
from app.db import connect, now
from app.errors import PrilavokError, UpstreamError

log = logging.getLogger("prilavok.sync")

MAX_PER_TICK = 10
MIN_AGE_S = 120          # give the buyer and the webhook a head start
RECHECK_S = 300
MAX_RECHECK_S = 6 * 3600
MAX_AGE_S = 3 * 24 * 3600


def _touch_attempt(attempt_id: int) -> None:
    with connect() as conn:
        conn.execute("UPDATE payment_attempts SET updated_at=? WHERE attempt_id=?", (now(), attempt_id))


def _touch_refund(rid: int) -> None:
    with connect() as conn:
        conn.execute("UPDATE refunds SET updated_at=? WHERE id=?", (now(), rid))


def open_items(t: float | None = None) -> dict[str, list[dict[str, Any]]]:
    t = now() if t is None else t
    with connect() as conn:
        unknown = conn.execute(
            "SELECT * FROM payment_attempts WHERE status='unknown' ORDER BY updated_at LIMIT ?", (MAX_PER_TICK,)).fetchall()
        pending = conn.execute(
            "SELECT * FROM payment_attempts WHERE status='pending' AND (payment_id IS NOT NULL OR kind='invoice') "
            "AND created_at < ? AND created_at > ? AND updated_at < ? - MAX(?, MIN((? - created_at) / 3, ?)) "
            "ORDER BY updated_at LIMIT ?",
            (t - MIN_AGE_S, t - MAX_AGE_S, t, RECHECK_S, t, MAX_RECHECK_S, MAX_PER_TICK)).fetchall()
        refunds = conn.execute(
            "SELECT * FROM refunds WHERE status IN ('unknown','pending') AND updated_at < ? - MAX(?, MIN((? - created_at) / 3, ?)) "
            "ORDER BY updated_at LIMIT ?", (t, MIN_AGE_S, t, MAX_RECHECK_S, MAX_PER_TICK)).fetchall()
    return {"unknown": [dict(r) for r in unknown], "pending": [dict(r) for r in pending],
            "refunds": [dict(r) for r in refunds]}


def sync_open() -> dict[str, int]:
    """One worker tick. Returns counters (also written to the audit log when anything was checked)."""
    from app.payments import refunds as rf
    from app.payments import service

    items = open_items()
    c = {"checked": 0, "settled": 0, "errors": 0}
    budget = MAX_PER_TICK

    def step(fn: Any, *a: Any) -> bool:
        nonlocal budget
        if budget <= 0:
            return False
        budget -= 1
        c["checked"] += 1
        try:
            fn(*a)
        except (UpstreamError, PrilavokError) as e:  # a mismatch or a shop's outage: logged, item stays for a person
            c["errors"] += 1
            log.warning("sync item failed", extra={"fields": {"fn": fn.__name__, "error": type(e).__name__}})
        return True

    for a in items["unknown"]:
        if not step(service.reconcile_attempt, a):
            break
    for a in items["pending"]:
        if not step(service.payment_finish, a["order_id"], None, None):
            break
        with connect() as conn:
            st = conn.execute("SELECT status FROM payment_attempts WHERE attempt_id=?", (a["attempt_id"],)).fetchone()[0]
        if st != "pending":
            c["settled"] += 1
        else:
            _touch_attempt(a["attempt_id"])
    for r in items["refunds"]:
        fn = rf.reconcile if r["status"] == "unknown" and not r["refund_id"] else rf.refresh
        if not step(fn, r["id"]):
            break
        with connect() as conn:
            st = conn.execute("SELECT status FROM refunds WHERE id=?", (r["id"],)).fetchone()[0]
        if st != r["status"]:
            c["settled"] += 1
        elif st == "pending" or r["refund_id"]:  # an «unknown» refund without an id keeps updated_at: its grace period
            _touch_refund(r["id"])
    if c["checked"]:
        audit.log(kind="worker", source="local", status="ok" if not c["errors"] else "partial", tool="sync_open",
                  args={}, result=c, duration_ms=None)
    return c
