"""The worker settles open payments and refunds on its own: lost webhooks, closed tabs, timeouts."""
from __future__ import annotations

from typing import Any

import pytest

from app import db
from app.mcp import tools
from app.payments import refunds, sync

BUYER = "web:sync-buyer"


def run(name: str, **a: Any) -> dict[str, Any]:
    return tools.run(name, a, BUYER, "test")


def order_status(oid: str) -> str:
    with db.connect() as conn:
        return str(conn.execute("SELECT status FROM orders WHERE order_id=?", (oid,)).fetchone()[0])


def age_everything(seconds: float) -> None:
    """Move every attempt and refund back in time, as if the buyer left the page long ago."""
    with db.connect() as conn:
        conn.execute("UPDATE payment_attempts SET created_at=created_at-?, updated_at=updated_at-?", (seconds, seconds))
        conn.execute("UPDATE refunds SET created_at=created_at-?, updated_at=updated_at-?", (seconds, seconds))


def new_order(env: dict[str, Any]) -> tuple[str, str]:
    o = run("checkout", shop_id="shop-a", items=[{"offer_id": "a1", "quantity": 1}])["result"]
    pid = run("payment_init", order_id=o["order_id"], cart_hash=o["cart_hash"])["result"]["payment_id"]
    return o["order_id"], pid


def test_paid_order_is_settled_without_buyer_or_webhook(env: dict[str, Any]) -> None:
    oid, pid = new_order(env)
    env["gw"]["shop-a"].settle(pid, "succeeded")      # paid on the YooKassa page; the webhook never came
    assert sync.sync_open()["checked"] == 0             # too fresh: the page and the webhook get a head start
    assert order_status(oid) == "payment_pending"
    age_everything(sync.MIN_AGE_S + sync.RECHECK_S + 1)
    c = sync.sync_open()
    assert c == {"checked": 1, "settled": 1, "errors": 0} and order_status(oid) == "paid"
    assert sync.sync_open()["checked"] == 0             # settled: never read again


def test_still_unpaid_is_rechecked_later_not_every_tick(env: dict[str, Any]) -> None:
    oid, _ = new_order(env)
    age_everything(sync.MIN_AGE_S + sync.RECHECK_S + 1)
    assert sync.sync_open() == {"checked": 1, "settled": 0, "errors": 0}
    assert sync.sync_open()["checked"] == 0             # re-checked after RECHECK_S, not on the next tick
    assert order_status(oid) == "payment_pending"


def test_amount_mismatch_is_not_marked_paid(env: dict[str, Any]) -> None:
    oid, pid = new_order(env)
    gw = env["gw"]["shop-a"]
    gw.payments[pid]["amount"]["value"] = "1.00"        # YooKassa reports another amount
    gw.settle(pid, "succeeded")
    age_everything(sync.MIN_AGE_S + sync.RECHECK_S + 1)
    c = sync.sync_open()
    assert c["errors"] == 1 and order_status(oid) != "paid"


def test_timeout_payment_found_by_the_worker(env: dict[str, Any]) -> None:
    """create_payment timed out and the list did not show it yet: the buyer gets «unknown», the worker finds it."""
    gw = env["gw"]["shop-a"]
    o = run("checkout", shop_id="shop-a", items=[{"offer_id": "a1", "quantity": 1}])["result"]
    gw.timeout_after_create, gw.payments_list_lag = True, 1
    r = run("payment_init", order_id=o["order_id"], cart_hash=o["cart_hash"])
    assert not r["ok"] and r["error"]["code"] == "PAYMENT_STATE_UNKNOWN"
    gw.payments_list_lag = 0
    age_everything(sync.MIN_AGE_S + 1)
    assert sync.sync_open()["checked"] >= 1
    with db.connect() as conn:
        rows = conn.execute("SELECT status, payment_id FROM payment_attempts WHERE order_id=?", (o["order_id"],)).fetchall()
    assert [r[0] for r in rows] == ["pending"] and rows[0][1] and len(gw.created) == 1  # found, not created again


@pytest.fixture()
def paid(env: dict[str, Any]) -> dict[str, Any]:
    oid, pid = new_order(env)
    env["gw"]["shop-a"].settle(pid, "succeeded")
    run("payment_finish", order_id=oid)
    return {"oid": oid, "gw": env["gw"]["shop-a"]}


def test_refund_timeout_with_lagging_list_is_never_refunded_twice(paid: dict[str, Any]) -> None:
    gw = paid["gw"]
    gw.timeout_after_refund, gw.refunds_list_lag = True, 1  # created in YooKassa, but not listed yet
    r = refunds.request(paid["oid"], BUYER, None, "")
    out = refunds.approve(r["id"], "operator")
    assert out["status"] == "unknown"                    # not released for a second approval
    with pytest.raises(Exception):
        refunds.approve(r["id"], "operator")
    gw.refunds_list_lag = 0                              # YooKassa lists it now
    age_everything(sync.MIN_AGE_S + 1)
    sync.sync_open()
    assert refunds.view(refunds._row(r["id"]))["status"] == "succeeded" and len(gw.refund_calls) == 1
    assert order_status(paid["oid"]) == "refunded"


def test_pending_refund_settled_by_the_worker(paid: dict[str, Any]) -> None:
    gw = paid["gw"]
    gw.refund_status = "pending"
    r = refunds.request(paid["oid"], BUYER, None, "")
    assert refunds.approve(r["id"], "operator")["status"] == "pending"
    for x in gw.refunds.values():
        x["status"] = "succeeded"
    age_everything(sync.MIN_AGE_S + 1)
    assert sync.sync_open()["settled"] == 1 and order_status(paid["oid"]) == "refunded"


def test_recheck_backs_off_with_age_and_ticks_are_bounded(env: dict[str, Any]) -> None:
    """MCP calls are a shared budget: old open payments are read every few hours, at most MAX_PER_TICK a tick."""
    for _ in range(sync.MAX_PER_TICK + 3):
        new_order(env)
    age_everything(24 * 3600)                            # a day old, last checked a day ago
    assert sync.sync_open()["checked"] == sync.MAX_PER_TICK
    assert sync.sync_open()["checked"] == 3              # the rest; the first ten wait
    assert sync.sync_open()["checked"] == 0
    with db.connect() as conn:                           # an hour later a day-old payment is still not due (8 h)
        conn.execute("UPDATE payment_attempts SET updated_at=updated_at-3600")
    assert sync.sync_open()["checked"] == 0
