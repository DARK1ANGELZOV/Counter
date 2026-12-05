"""Receipts (54-ФЗ) for the YooKassa hackathon test shop: built from the frozen order, contact required."""
from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

import pytest

from app import db
from app.mcp import tools

BUYER = "web:rc"


def run(name: str, **a: Any) -> dict[str, Any]:
    return tools.run(name, a, BUYER, "test")


@pytest.fixture()
def receipts_on(env: Any) -> Any:
    with db.connect() as conn:
        conn.execute("UPDATE shops SET receipt_json=? WHERE shop_id='shop-a'",
                     (json.dumps({"enabled": True, "tax_system_code": 1, "vat_code": 1}),))
        conn.execute("UPDATE offers SET delivery_json=? WHERE offer_id='a1'", ('[{"cost": "250.00", "days": "3-5"}]',))
    return env


def test_contact_is_required_when_shop_sends_receipts(receipts_on: Any) -> None:
    r = run("checkout", shop_id="shop-a", items=[{"offer_id": "a1"}])
    assert not r["ok"] and r["error"]["code"] == "VALIDATION_FAILED" and r["error"]["details"]["need"] == "contact"


def test_receipt_matches_order_and_amount(receipts_on: Any) -> None:
    o = run("checkout", shop_id="shop-a", items=[{"offer_id": "a1", "quantity": 2}], fulfillment="delivery",
            address="Уфа, ул. Тестовая, 1", contact="buyer@example.com")["result"]
    assert o["total"] == "13230.00" and o["receipt_to"] == "b***@example.com"
    p = run("payment_init", order_id=o["order_id"], cart_hash=o["cart_hash"])
    assert p["ok"], p
    rec = receipts_on["gw"]["shop-a"].created[-1]["receipt"]
    assert rec["customer"] == {"email": "buyer@example.com"} and rec["internet"] is True and rec["tax_system_code"] == 1
    lines = [(i["description"], i["amount"]["value"], i["quantity"], i["payment_subject"]) for i in rec["items"]]
    assert lines == [("Перфоратор Альфа", "6490.00", 2, "commodity"), ("Доставка", "250.00", 1, "service")]
    total = sum(Decimal(i["amount"]["value"]) * i["quantity"] for i in rec["items"])
    assert total == Decimal(p["result"]["amount"])


def test_phone_is_normalized_and_bad_contact_rejected(receipts_on: Any) -> None:
    o = run("checkout", shop_id="shop-a", items=[{"offer_id": "a1"}], contact="+7 (900) 123-45-67")["result"]
    assert o["receipt_to"] == "+79***67"
    bad = run("checkout", shop_id="shop-a", items=[{"offer_id": "a1"}], contact="12345")
    assert not bad["ok"] and "Телефон" in bad["error"]["message"]


def test_contact_not_stored_in_audit_in_clear(receipts_on: Any) -> None:
    run("checkout", shop_id="shop-a", items=[{"offer_id": "a1"}], contact="secret.buyer@example.com")
    with db.connect() as conn:
        blob = " ".join(r[0] or "" for r in conn.execute("SELECT args_json FROM audit"))
    assert "secret.buyer@example.com" not in blob


def test_receipt_tampering_blocks_payment(receipts_on: Any) -> None:
    o = run("checkout", shop_id="shop-a", items=[{"offer_id": "a1"}], contact="b@example.com")["result"]
    with db.connect() as conn:  # someone changes the stored line price; the order total stays
        items = json.loads(conn.execute("SELECT items_json FROM orders WHERE order_id=?", (o["order_id"],)).fetchone()[0])
        items[0]["unit_price"] = "1.00"
        conn.execute("UPDATE orders SET items_json=? WHERE order_id=?", (json.dumps(items), o["order_id"]))
    p = run("payment_init", order_id=o["order_id"], cart_hash=o["cart_hash"])
    assert not p["ok"] and p["error"]["code"] == "MANDATE_VIOLATION"
    assert receipts_on["gw"]["shop-a"].created == []


def test_order_receipt_after_payment(receipts_on: Any) -> None:
    o = run("checkout", shop_id="shop-a", items=[{"offer_id": "a1"}], contact="b@example.com")["result"]
    pid = run("payment_init", order_id=o["order_id"], cart_hash=o["cart_hash"])["result"]["payment_id"]
    assert run("order_receipt", order_id=o["order_id"])["result"]["receipts"] == []
    receipts_on["gw"]["shop-a"].settle(pid, "succeeded")
    run("payment_finish", order_id=o["order_id"])
    r = run("order_receipt", order_id=o["order_id"])["result"]
    assert r["receipts"][0]["status"] == "succeeded"


def test_hackathon_tool_names_are_resolved(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.payments import gateway
    gw = gateway.YooKassaMCPGateway.__new__(gateway.YooKassaMCPGateway)
    gw.url = "https://mcp.example/hackathon"
    gateway._SERVER_TOOLS[gw.url] = {"create_payment", "get_payment", "get_payments", "get_refunds", "get_receipts"}
    assert gw._resolve("get_payments_list") == "get_payments" and gw._resolve("get_refunds_list") == "get_refunds"
    assert gw._resolve("get_payment") == "get_payment"
    assert gateway.canonical("get_payments") == "get_payments_list"
