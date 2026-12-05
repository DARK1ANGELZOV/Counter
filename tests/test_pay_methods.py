"""Invoices, saved cards (one-click), YooKassa webhooks, comparison by characteristics."""
from __future__ import annotations

from typing import Any

import pytest

from app import db
from app.mcp import tools
from app.payments import service

BUYER = "web:pm-buyer"


def run(name: str, buyer: str = BUYER, channel: str = "test", **a: Any) -> dict[str, Any]:
    return tools.run(name, a, buyer, channel)


def order(qty: int = 1, buyer: str = BUYER) -> dict[str, Any]:
    r = run("checkout", buyer=buyer, shop_id="shop-a", items=[{"offer_id": "a1", "quantity": qty}])
    assert r["ok"], r
    return r["result"]


def status(oid: str) -> str:
    with db.connect() as conn:
        return str(conn.execute("SELECT status FROM orders WHERE order_id=?", (oid,)).fetchone()[0])


# ---------------- invoices
def test_invoice_is_created_from_order_and_paid(env: Any) -> None:
    gw = env["gw"]["shop-a"]
    o = order(2)
    r = run("pay", order_id=o["order_id"], cart_hash=o["cart_hash"], method="invoice")
    assert r["ok"] and r["result"]["kind"] == "invoice" and r["result"]["confirmation_url"].startswith("https://invoice.test/")
    inv = gw.invoices[r["result"]["invoice_id"]]
    assert inv["amount"]["value"] == "12980.00" and inv["cart"] == [
        {"description": "Перфоратор Альфа", "price": {"value": "6490.00", "currency": "RUB"}, "quantity": 2}]
    assert status(o["order_id"]) == "payment_pending"
    again = run("pay", order_id=o["order_id"], cart_hash=o["cart_hash"], method="invoice")
    assert again["result"]["deduplicated"] and len(gw.invoices) == 1  # no second invoice
    gw.pay_invoice(inv["id"])
    fin = run("payment_finish", order_id=o["order_id"])
    assert fin["result"]["order"]["status"] == "paid"


def test_invoice_with_wrong_amount_is_not_given_out(env: Any) -> None:
    gw = env["gw"]["shop-a"]
    real = gw.call

    def tamper(tool: str, a: dict[str, Any]) -> dict[str, Any]:
        res = real(tool, a)
        if tool == "create_invoice":
            res["amount"] = {"value": "1.00", "currency": "RUB"}
        return res
    gw.call = tamper  # type: ignore[method-assign]
    o = order()
    r = run("pay", order_id=o["order_id"], cart_hash=o["cart_hash"], method="invoice")
    assert not r["ok"] and r["error"]["code"] == "MANDATE_VIOLATION"


# ---------------- saved card / autopayment
def test_saved_card_requires_consent_and_works_in_one_click(env: Any) -> None:
    gw = env["gw"]["shop-a"]
    o = order()
    p = run("pay", order_id=o["order_id"], cart_hash=o["cart_hash"], save_card=True)["result"]
    assert gw.created[-1].get("save") is True  # save_payment_method=required was sent
    gw.settle(p["payment_id"], "succeeded")
    run("payment_finish", order_id=o["order_id"])
    saved = run("saved_methods", shop_id="shop-a")["result"]["saved"]
    assert len(saved) == 1
    o2 = order()
    r = run("pay", order_id=o2["order_id"], cart_hash=o2["cart_hash"], method="saved", saved_id=saved[0]["id"])
    assert r["ok"] and gw.created[-1]["payment_method_id"] == "pm-" + p["payment_id"]
    assert status(o2["order_id"]) == "paid" and r["result"]["confirmation_url"] is None


def test_no_card_saved_without_consent(env: Any) -> None:
    gw = env["gw"]["shop-a"]
    o = order()
    p = run("pay", order_id=o["order_id"], cart_hash=o["cart_hash"])["result"]
    assert "save" not in gw.created[-1]
    gw.payments[p["payment_id"]]["payment_method_id"] = "pm-x"  # even if YooKassa returned one
    gw.settle(p["payment_id"], "succeeded")
    run("payment_finish", order_id=o["order_id"])
    assert run("saved_methods")["result"]["saved"] == []


def test_saved_card_is_private_and_forgettable(env: Any) -> None:
    gw = env["gw"]["shop-a"]
    o = order()
    p = run("pay", order_id=o["order_id"], cart_hash=o["cart_hash"], save_card=True)["result"]
    gw.settle(p["payment_id"], "succeeded")
    run("payment_finish", order_id=o["order_id"])
    sid = run("saved_methods")["result"]["saved"][0]["id"]
    other = order(buyer="web:someone-else")
    r = run("pay", buyer="web:someone-else", order_id=other["order_id"], cart_hash=other["cart_hash"], method="saved", saved_id=sid)
    assert not r["ok"] and r["error"]["code"] == "NOT_FOUND"
    assert run("forget_method", saved_id=sid)["ok"]
    o3 = order()
    r3 = run("pay", order_id=o3["order_id"], cart_hash=o3["cart_hash"], method="saved", saved_id=sid)
    assert not r3["ok"]


def test_ai_agent_and_mcp_cannot_use_ui_tools(env: Any) -> None:
    from app.agents import buyer_agent, local_llm
    for t in ("pay", "saved_methods", "forget_method"):
        assert t not in tools.TOOLS
        assert t not in {d["name"] for d in buyer_agent.tool_defs()}
        assert t not in {d["function"]["name"] for d in local_llm.tool_defs()}
        r = tools.run(t, {}, BUYER, "agent")
        assert not r["ok"] and r["error"]["code"] == "UNKNOWN_TOOL"
    pa = tools.run("payment_init", {"order_id": "x", "cart_hash": "y" * 16, "save_card": True}, BUYER, "agent")
    assert not pa["ok"] and pa["error"]["code"] == "INVALID_ARGUMENTS"


# ---------------- webhooks
def test_webhook_payment_and_refund_events(env: Any) -> None:
    gw = env["gw"]["shop-a"]
    o = order()
    p = run("payment_init", order_id=o["order_id"], cart_hash=o["cart_hash"])["result"]
    gw.settle(p["payment_id"], "succeeded")
    r = service.handle_webhook("shop-a", {"event": "payment.succeeded", "object": {"id": p["payment_id"], "status": "succeeded"}}, "185.71.76.5")
    assert r["order_status"] == "paid" and not r["duplicate"]
    assert service.handle_webhook("shop-a", {"event": "payment.succeeded", "object": {"id": p["payment_id"]}}, "185.71.76.5")["duplicate"]
    from app.payments import refunds
    gw.refund_status = "pending"
    rq = refunds.request(o["order_id"], BUYER, None, "")
    ap = refunds.approve(rq["id"], "operator")
    assert ap["status"] == "pending"
    for x in gw.refunds.values():
        x["status"] = "succeeded"
    w = service.handle_webhook("shop-a", {"event": "refund.succeeded", "object": {"id": ap["refund_id"]}}, "185.71.76.5")
    assert w["refund_status"] == "succeeded" and status(o["order_id"]) == "refunded"
    stats = service.webhook_stats("shop-a")
    assert stats["count"] == 2 and stats["last_event"] == "refund.succeeded"


def test_webhook_for_invoice_payment_links_the_order(env: Any) -> None:
    gw = env["gw"]["shop-a"]
    o = order()
    inv = run("pay", order_id=o["order_id"], cart_hash=o["cart_hash"], method="invoice")["result"]
    pid = gw.pay_invoice(inv["invoice_id"])
    r = service.handle_webhook("shop-a", {"event": "payment.succeeded", "object": {"id": pid}}, "185.71.76.5")
    assert r["order_status"] == "paid"


def test_webhook_source_ip_check() -> None:
    pytest.importorskip("mcp.server.mcpserver")
    from app.security.net import yookassa_ip
    assert yookassa_ip("185.71.76.10") and yookassa_ip("77.75.156.11") and yookassa_ip("2a02:5180::1")
    assert not yookassa_ip("8.8.8.8") and not yookassa_ip("77.75.156.12") and not yookassa_ip(None)


def test_webhook_http_rejects_foreign_ip(env: Any) -> None:
    pytest.importorskip("mcp.server.mcpserver")
    from fastapi.testclient import TestClient

    from app import main
    c = TestClient(main.app)
    body = {"type": "notification", "event": "payment.succeeded", "object": {"id": "x"}}
    r = c.post("/webhooks/yookassa/shop-a", json=body, headers={"X-Real-IP": "8.8.8.8"})
    assert r.status_code == 403  # TestClient peer is not localhost → the header is not trusted, and the peer is not YooKassa


# ---------------- comparison by characteristics
def test_compare_by_characteristics(env: Any) -> None:
    from app.catalog import importer
    importer.import_offers("shop-b", [{"offer_id": "b1", "name": "Перфоратор Бета", "description": "", "price": "7290.00",
                                       "currency": "RUB", "url": None, "available": 1, "vendor": "B", "category": "П",
                                       "params": {"Мощность": "900 Вт", "Энергия удара": "3 Дж", "Вес": "2.9 кг"}}])
    importer.import_offers("shop-a", [{"offer_id": "a1", "name": "Перфоратор Альфа", "description": "", "price": "6490.00",
                                       "currency": "RUB", "url": None, "available": 1, "vendor": "A", "category": "П",
                                       "params": {"Мощность": "800 Вт", "Энергия удара": "2.6 Дж", "Вес": "2.6 кг"}}])
    r = run("compare_offers", items=[{"shop_id": "shop-a", "offer_id": "a1"}, {"shop_id": "shop-b", "offer_id": "b1"}])["result"]
    rows = {x["key"]: x for x in r["specs"]["rows"]}
    assert rows["Мощность"]["best"] == [1] and rows["Энергия удара"]["best"] == [1] and rows["Вес"]["best"] == [0]
    assert r["best"]["offer_id"] == "a1"  # cheaper
    assert "Бета" in r["specs"]["verdict"]["text"]  # stronger (2 of 3 scored params)


def test_new_dialog_keeps_buyer_and_lists_dialogs(env: Any) -> None:
    pytest.importorskip("mcp.server.mcpserver")
    from fastapi.testclient import TestClient

    from app import main
    c = TestClient(main.app)
    first = c.post("/api/chat/session").json()
    second = c.post("/api/chat/session", json={"same_buyer_as": first["session_id"]}).json()
    assert second["buyer_id"] == first["buyer_id"] and second["session_id"] != first["session_id"]
    other = c.post("/api/chat/session").json()
    assert other["buyer_id"] != first["buyer_id"]
    ids = {d["session_id"] for d in c.get(f"/api/view/{second['session_id']}/dialogs").json()}
    assert ids == {first["session_id"], second["session_id"]}  # never another buyer's dialogs
