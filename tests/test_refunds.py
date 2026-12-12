"""Refunds through create_refund: amount from the order, operator approval, no over-refund, no duplicates, receipts."""
from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

import pytest

from app import db
from app.errors import InvalidState, MandateViolation, ValidationFailed
from app.mcp import tools
from app.payments import refunds

BUYER = "web:refund-buyer"


def run(name: str, buyer: str = BUYER, **a: Any) -> dict[str, Any]:
    return tools.run(name, a, buyer, "test")


@pytest.fixture()
def paid(env: Any) -> dict[str, Any]:
    """Order: 2 × a1 (6490) + delivery 250 = 13230, paid, receipts on."""
    with db.connect() as conn:
        conn.execute("UPDATE shops SET receipt_json=? WHERE shop_id='shop-a'",
                     (json.dumps({"enabled": True, "tax_system_code": 1, "vat_code": 1}),))
        conn.execute("UPDATE offers SET delivery_json=? WHERE offer_id='a1'", ('[{"cost": "250.00", "days": "3-5"}]',))
    importer_rows = [{"offer_id": "a1", "quantity": 2}]
    o = run("checkout", shop_id="shop-a", items=importer_rows, fulfillment="delivery", address="Уфа, ул. Тестовая, 1",
            contact="buyer@example.com")["result"]
    pid = run("payment_init", order_id=o["order_id"], cart_hash=o["cart_hash"])["result"]["payment_id"]
    env["gw"]["shop-a"].settle(pid, "succeeded")
    run("payment_finish", order_id=o["order_id"])
    return {"order": o, "pid": pid, "gw": env["gw"]["shop-a"]}


def status(order_id: str) -> str:
    with db.connect() as conn:
        return str(conn.execute("SELECT status FROM orders WHERE order_id=?", (order_id,)).fetchone()[0])


def test_partial_then_full_with_receipts(paid: dict[str, Any]) -> None:
    oid, gw = paid["order"]["order_id"], paid["gw"]
    r1 = run("request_return", order_id=oid, items=[{"offer_id": "a1", "quantity": 1}], reason="Не подошёл")["result"]
    assert r1["kind"] == "partial" and r1["amount"] == "6490.00" and r1["status"] == "requested"
    assert gw.refund_calls == []  # a request moves no money
    a1 = refunds.approve(r1["id"], "operator")
    assert a1["status"] == "succeeded" and status(oid) == "partially_refunded"
    call = gw.refund_calls[-1]
    assert call["amount"] == {"value": "6490.00", "currency": "RUB"} and call["payment_id"] == paid["pid"]
    assert [(i["description"], i["quantity"], i["amount"]["value"]) for i in call["receipt"]["items"]] == [("Перфоратор Альфа", 1, "6490.00")]
    # the rest: second item + delivery
    r2 = refunds.request(oid, BUYER, None, "Верну всё")
    assert r2["amount"] == "6740.00" and r2["delivery"] == "250.00" and r2["kind"] == "partial"
    refunds.approve(r2["id"], "operator")
    assert status(oid) == "refunded"
    lines = [(i["description"], i["amount"]["value"]) for i in gw.refund_calls[-1]["receipt"]["items"]]
    assert lines == [("Перфоратор Альфа", "6490.00"), ("Доставка", "250.00")]
    total = sum(Decimal(c["amount"]["value"]) for c in gw.refund_calls)
    assert total == Decimal(paid["order"]["total"])
    rc = refunds.refund_receipts(r2["id"])
    assert rc["receipts"][0]["type"] == "refund" and rc["receipts"][0]["status"] == "succeeded"


def test_full_return_in_one_go(paid: dict[str, Any]) -> None:
    r = refunds.request(paid["order"]["order_id"], BUYER, None, "")
    assert r["kind"] == "full" and r["amount"] == "13230.00"
    refunds.approve(r["id"], "operator")
    assert status(paid["order"]["order_id"]) == "refunded"


def test_cannot_return_more_than_bought(paid: dict[str, Any]) -> None:
    oid = paid["order"]["order_id"]
    bad = run("request_return", order_id=oid, items=[{"offer_id": "a1", "quantity": 3}])
    assert not bad["ok"] and "не больше 2" in bad["error"]["message"]
    refunds.request(oid, BUYER, [{"offer_id": "a1", "quantity": 2}], "")
    again = run("request_return", order_id=oid, items=[{"offer_id": "a1", "quantity": 1}])
    assert not again["ok"]  # both items are already in a pending request


def test_amount_cannot_be_passed_by_agent(paid: dict[str, Any]) -> None:
    r = run("request_return", order_id=paid["order"]["order_id"], amount="99999")
    assert not r["ok"] and r["error"]["code"] == "INVALID_ARGUMENTS"


def test_foreign_order_and_unpaid_order(paid: dict[str, Any]) -> None:
    r = run("request_return", buyer="web:intruder", order_id=paid["order"]["order_id"])
    assert not r["ok"] and r["error"]["code"] == "NOT_FOUND"
    o2 = run("checkout", shop_id="shop-a", items=[{"offer_id": "a1"}], contact="b@example.com")["result"]
    r2 = run("request_return", order_id=o2["order_id"])
    assert not r2["ok"] and r2["error"]["code"] == "INVALID_STATE"


def test_double_approve_creates_one_refund(paid: dict[str, Any]) -> None:
    r = refunds.request(paid["order"]["order_id"], BUYER, [{"offer_id": "a1", "quantity": 1}], "")
    refunds.approve(r["id"], "operator")
    with pytest.raises(InvalidState):
        refunds.approve(r["id"], "operator")
    assert len(paid["gw"].refund_calls) == 1


def test_tampered_request_is_rejected_at_approval(paid: dict[str, Any]) -> None:
    r = refunds.request(paid["order"]["order_id"], BUYER, [{"offer_id": "a1", "quantity": 1}], "")
    with db.connect() as conn:
        conn.execute("UPDATE refunds SET amount='13230.00' WHERE id=?", (r["id"],))
    with pytest.raises(MandateViolation):
        refunds.approve(r["id"], "operator")
    assert paid["gw"].refund_calls == []


def test_refunds_made_outside_prilavok_are_counted(paid: dict[str, Any]) -> None:
    gw = paid["gw"]
    gw.call("create_refund", {"payment_id": paid["pid"], "amount": {"value": "13000.00", "currency": "RUB"}})
    r = refunds.request(paid["order"]["order_id"], BUYER, [{"offer_id": "a1", "quantity": 1}], "")
    with pytest.raises(MandateViolation, match="уже возвращено"):
        refunds.approve(r["id"], "operator")


def test_timeout_is_reconciled_not_repeated(paid: dict[str, Any]) -> None:
    gw = paid["gw"]
    gw.timeout_after_refund = True
    r = refunds.request(paid["order"]["order_id"], BUYER, [{"offer_id": "a1", "quantity": 1}], "")
    out = refunds.approve(r["id"], "operator")
    assert out["status"] == "succeeded" and len(gw.refund_calls) == 1  # found by trace token, not created again


def test_pending_refund_then_refresh(paid: dict[str, Any]) -> None:
    gw = paid["gw"]
    gw.refund_status = "pending"
    r = refunds.request(paid["order"]["order_id"], BUYER, [{"offer_id": "a1", "quantity": 1}], "")
    out = refunds.approve(r["id"], "operator")
    assert out["status"] == "pending" and status(paid["order"]["order_id"]) == "paid"
    for x in gw.refunds.values():
        x["status"] = "succeeded"
    assert refunds.refresh(r["id"])["status"] == "succeeded"
    assert status(paid["order"]["order_id"]) == "partially_refunded"


def test_reject_and_contact_required(paid: dict[str, Any]) -> None:
    r = refunds.request(paid["order"]["order_id"], BUYER, None, "")
    assert refunds.reject(r["id"], "operator", "товар повреждён покупателем")["status"] == "rejected"
    # after a rejection the items can be requested again
    assert refunds.request(paid["order"]["order_id"], BUYER, None, "")["status"] == "requested"
    with db.connect() as conn:
        conn.execute("UPDATE orders SET contact_json=NULL WHERE order_id=?", (paid["order"]["order_id"],))
    r3 = refunds.list_all("requested")[0]
    with pytest.raises(ValidationFailed):
        refunds.approve(r3["id"], "operator")
    assert refunds.list_all("requested")[0]["id"] == r3["id"]  # not stuck in «creating»: can be fixed and approved later


def test_lagging_refund_list_cannot_allow_over_refund(paid: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    oid = paid["order"]["order_id"]
    r1 = refunds.request(oid, BUYER, [{"offer_id": "a1", "quantity": 2}], "")
    refunds.approve(r1["id"], "operator")
    monkeypatch.setattr(refunds, "_remote_total", lambda gw, pid: Decimal("0"))  # YooKassa list has not caught up
    with db.connect() as conn:  # a stale extra request for the same goods slipped in directly
        conn.execute("INSERT INTO refunds(order_id,shop_id,kind,amount,lines_json,delivery,reason,status,requested_by,trace,"
                     "created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,0,0)",
                     (oid, "shop-a", "partial", "12980.00", json.dumps([{"offer_id": "a1", "name": "x", "quantity": 2,
                      "unit_price": "6490.00"}]), None, "", "requested", BUYER, "Rdup"))
        rid = conn.execute("SELECT MAX(id) FROM refunds").fetchone()[0]
    with pytest.raises((MandateViolation, ValidationFailed, InvalidState)):
        refunds.approve(rid, "operator")
    assert len(paid["gw"].refund_calls) == 1


def test_timeout_with_lagging_list_never_refunds_twice(paid: dict[str, Any]) -> None:
    """create_refund timed out and YooKassa does not list the refund yet: the request must not be released."""
    gw = paid["gw"]
    gw.timeout_after_refund, gw.refunds_list_lag = True, 1
    r = refunds.request(paid["order"]["order_id"], BUYER, [{"offer_id": "a1", "quantity": 1}], "")
    assert refunds.approve(r["id"], "operator")["status"] == "unknown"
    with pytest.raises(InvalidState):
        refunds.approve(r["id"], "operator")          # a second approval would refund twice
    gw.refunds_list_lag = 0
    assert refunds.reconcile(r["id"])["status"] == "succeeded" and len(gw.refund_calls) == 1


# ---------------------------------------------------------------- evidence journal
def test_journal_of_a_paid_and_refunded_order(paid: dict[str, Any]) -> None:
    from app.orders import journal
    oid = paid["order"]["order_id"]
    j = journal.build(oid, BUYER)
    events = [t["event"] for t in j["timeline"]]
    assert events[0] == "checkout" and "payment_created" in events and "status:paid" in events
    assert j["total"] == "13230.00" and j["all_checks_ok"] is True
    assert all(c["ok"] for c in j["checks"]) and len(j["checks"]) == 4
    r = refunds.request(oid, BUYER, None, "Не подошёл")
    refunds.approve(r["id"], "operator")
    j2 = journal.build(oid, BUYER)
    assert any(t["event"] == "refund" and "succeeded" in t["text"] for t in j2["timeline"]) and j2["all_checks_ok"] is True
    assert "buyer@example.com" not in json.dumps(j2, ensure_ascii=False)       # no personal data in the journal


def test_journal_shows_a_failed_check_instead_of_hiding_it(paid: dict[str, Any]) -> None:
    from app.orders import journal
    oid = paid["order"]["order_id"]
    with db.connect() as conn:
        conn.execute("UPDATE payment_attempts SET amount='1.00' WHERE order_id=?", (oid,))   # a tampered record
    j = journal.build(oid, BUYER)
    assert j["all_checks_ok"] is False
    assert j["checks"][0]["ok"] is False and "1.00" in j["checks"][0]["detail"]


def test_journal_is_private_to_buyer_and_shop(paid: dict[str, Any]) -> None:
    from app.errors import NotFound
    from app.orders import journal
    oid = paid["order"]["order_id"]
    with pytest.raises(NotFound):
        journal.build(oid, "web:someone-else")
    with pytest.raises(NotFound):
        journal.build(oid, None, "shop-b")                                      # another shop's cabinet
    assert journal.build(oid, None, "shop-a")["order_id"] == oid
