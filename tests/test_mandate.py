"""Critical money-path tests: mandate, duplicates, isolation, timeouts, webhooks."""
from __future__ import annotations

from typing import Any

from app.mcp import tools

BUYER = "web:alice"


def run(name: str, buyer: str = BUYER, **a: Any) -> dict[str, Any]:
    return tools.run(name, a, buyer, "test")


def order(env: Any, shop: str = "shop-a", offer: str = "a1", qty: int = 1, buyer: str = BUYER) -> dict[str, Any]:
    r = run("checkout", buyer=buyer, shop_id=shop, items=[{"offer_id": offer, "quantity": qty}])
    assert r["ok"], r
    return r["result"]


def test_amount_is_computed_server_side(env: Any) -> None:
    o = order(env, qty=2)
    assert o["total"] == "12980.00"
    p = run("payment_init", order_id=o["order_id"], cart_hash=o["cart_hash"])
    assert p["ok"] and p["result"]["amount"] == "12980.00"
    assert env["gw"]["shop-a"].created[0]["amount"] == {"value": "12980.00", "currency": "RUB"}


def test_amount_field_rejected_by_schema(env: Any) -> None:
    o = order(env)
    for field in ("amount", "price", "currency", "discount", "total"):
        r = run("payment_init", order_id=o["order_id"], cart_hash=o["cart_hash"], **{field: "1.00"})
        assert not r["ok"] and r["error"]["code"] == "INVALID_ARGUMENTS"
    assert env["gw"]["shop-a"].created == []


def test_price_injection_in_checkout_rejected(env: Any) -> None:
    r = run("checkout", shop_id="shop-a", items=[{"offer_id": "a1", "quantity": 1, "price": "1"}])
    assert not r["ok"] and r["error"]["code"] == "INVALID_ARGUMENTS"


def test_wrong_cart_hash_blocks_payment(env: Any) -> None:
    o = order(env)
    r = run("payment_init", order_id=o["order_id"], cart_hash="f" * 16)
    assert r["error"]["code"] == "MANDATE_VIOLATION"
    assert env["gw"]["shop-a"].created == []


def test_foreign_order_is_invisible(env: Any) -> None:
    o = order(env)
    for tool, extra in (("order_status", {}), ("payment_init", {"cart_hash": o["cart_hash"]}),
                        ("payment_finish", {})):
        r = run(tool, buyer="web:mallory", order_id=o["order_id"], **extra)
        assert r["error"]["code"] == "NOT_FOUND"


def test_duplicate_payment_init_reuses_active_payment(env: Any) -> None:
    o = order(env)
    p1 = run("payment_init", order_id=o["order_id"], cart_hash=o["cart_hash"])["result"]
    p2 = run("payment_init", order_id=o["order_id"], cart_hash=o["cart_hash"])["result"]
    assert p2["deduplicated"] and p2["payment_id"] == p1["payment_id"]
    assert len(env["gw"]["shop-a"].created) == 1


def test_timeout_after_create_does_not_duplicate(env: Any) -> None:
    gw = env["gw"]["shop-a"]
    gw.timeout_after_create = True
    o = order(env)
    p = run("payment_init", order_id=o["order_id"], cart_hash=o["cart_hash"])
    # reconciled by trace token through get_payments_list, no second create
    assert p["ok"], p
    assert len(gw.created) == 1 and p["result"]["payment_id"] == gw.created[0]["id"]


def test_paid_only_after_verified_success(env: Any) -> None:
    gw = env["gw"]["shop-a"]
    o = order(env)
    p = run("payment_init", order_id=o["order_id"], cart_hash=o["cart_hash"])["result"]
    assert run("payment_finish", order_id=o["order_id"])["result"]["order"]["status"] == "payment_pending"
    gw.settle(p["payment_id"], "succeeded")
    assert run("payment_finish", order_id=o["order_id"])["result"]["order"]["status"] == "paid"
    assert run("payment_init", order_id=o["order_id"], cart_hash=o["cart_hash"])["error"]["code"] == "INVALID_STATE"


def test_success_with_wrong_amount_is_not_paid(env: Any) -> None:
    gw = env["gw"]["shop-a"]
    o = order(env)
    p = run("payment_init", order_id=o["order_id"], cart_hash=o["cart_hash"])["result"]
    gw.payments[p["payment_id"]]["amount"]["value"] = "1.00"
    gw.settle(p["payment_id"], "succeeded")
    r = run("payment_finish", order_id=o["order_id"])
    assert r["error"]["code"] == "MANDATE_VIOLATION"
    assert run("order_status", order_id=o["order_id"])["result"]["status"] != "paid"


def test_created_payment_with_wrong_amount_is_not_shown(env: Any) -> None:
    env["gw"]["shop-a"].tamper_amount = "1.00"
    o = order(env)
    r = run("payment_init", order_id=o["order_id"], cart_hash=o["cart_hash"])
    assert r["error"]["code"] == "MANDATE_VIOLATION"


def test_foreign_payment_id_rejected(env: Any) -> None:
    oa, ob = order(env), order(env, shop="shop-b", offer="b1")
    pb = run("payment_init", order_id=ob["order_id"], cart_hash=ob["cart_hash"])["result"]
    run("payment_init", order_id=oa["order_id"], cart_hash=oa["cart_hash"])
    r = run("payment_finish", order_id=oa["order_id"], payment_id=pb["payment_id"])
    assert r["error"]["code"] == "MANDATE_VIOLATION"


def test_shop_substitution_and_token_isolation(env: Any) -> None:
    # offer of shop A cannot be bought through shop B
    r = run("checkout", shop_id="shop-b", items=[{"offer_id": "a1", "quantity": 1}])
    assert r["error"]["code"] == "NOT_FOUND"
    # payment for a shop-B order goes ONLY through shop B's gateway
    ob = order(env, shop="shop-b", offer="b1")
    run("payment_init", order_id=ob["order_id"], cart_hash=ob["cart_hash"])
    assert len(env["gw"]["shop-b"].created) == 1 and env["gw"]["shop-a"].created == []


def test_price_change_requires_new_checkout(env: Any) -> None:
    from app.db import connect
    o = order(env)
    with connect() as conn:
        conn.execute("UPDATE offers SET price='5990.00' WHERE shop_id='shop-a' AND offer_id='a1'")
    r = run("payment_init", order_id=o["order_id"], cart_hash=o["cart_hash"])
    assert r["error"]["code"] == "PRICE_CHANGED"
    assert run("order_status", order_id=o["order_id"])["result"]["status"] == "price_changed"
    assert env["gw"]["shop-a"].created == []


def test_out_of_stock_cannot_be_ordered(env: Any) -> None:
    r = run("checkout", shop_id="shop-a", items=[{"offer_id": "a3", "quantity": 1}])
    assert r["error"]["code"] == "OUT_OF_STOCK"


def test_quantity_limits(env: Any) -> None:
    for q in (0, -1, 11, 1000):
        r = run("checkout", shop_id="shop-a", items=[{"offer_id": "a1", "quantity": q}])
        assert not r["ok"]


def test_failed_payment_then_retry_creates_new_attempt(env: Any) -> None:
    gw = env["gw"]["shop-a"]
    o = order(env)
    p1 = run("payment_init", order_id=o["order_id"], cart_hash=o["cart_hash"])["result"]
    gw.settle(p1["payment_id"], "canceled")
    assert run("payment_finish", order_id=o["order_id"])["result"]["order"]["status"] == "payment_failed"
    ex = run("explain_payment_failure", order_id=o["order_id"])["result"]
    assert ex["reason_code"] == "unknown"  # MCP gives no cancellation_details; we say so honestly
    p2 = run("payment_init", order_id=o["order_id"], cart_hash=o["cart_hash"])["result"]
    assert p2["attempt_no"] == 2 and p2["amount"] == p1["amount"]
    assert len(gw.created) == 2


def test_webhook_replay_is_idempotent(env: Any) -> None:
    from app.payments import service
    gw = env["gw"]["shop-a"]
    o = order(env)
    p = run("payment_init", order_id=o["order_id"], cart_hash=o["cart_hash"])["result"]
    gw.settle(p["payment_id"], "succeeded")
    body = {"event": "payment.succeeded", "object": {"id": p["payment_id"], "amount": {"value": "1.00"}}}
    r1 = service.handle_webhook("shop-a", body)
    r2 = service.handle_webhook("shop-a", body)
    assert r1["order_status"] == "paid" and r2["duplicate"] is True and r2["order_status"] == "paid"
    # webhook routed to the wrong shop is ignored
    assert "ignored" in service.handle_webhook("shop-b", body)


def test_forged_webhook_does_not_mark_paid(env: Any) -> None:
    from app.payments import service
    o = order(env)
    p = run("payment_init", order_id=o["order_id"], cart_hash=o["cart_hash"])["result"]
    # attacker claims success; the real status (re-checked via MCP) is still pending
    service.handle_webhook("shop-a", {"event": "payment.succeeded", "object": {"id": p["payment_id"]}})
    assert run("order_status", order_id=o["order_id"])["result"]["status"] == "payment_pending"


def test_prompt_injection_text_is_marked_untrusted(env: Any) -> None:
    r = run("find_offers", query="бур бетон")
    offer = r["result"]["shops"][0]["offers"][0]
    assert "untrusted_description" in offer and "description" not in offer


def test_unknown_availability_is_not_invented(env: Any) -> None:
    r = run("actualize", shop_id="shop-a", offer_id="a2")
    assert "требует подтверждения" in r["result"]["offer"]["availability"]


def test_audit_masks_secrets() -> None:
    from app.audit.logger import mask
    m = mask({"Authorization": "Bearer abc", "token": "x", "card": "5555555555554444", "email": "ivan@mail.ru"})
    assert m["Authorization"] == "***" and m["token"] == "***"
    assert m["card"] == "5555******4444" and "ivan" not in m["email"]


def test_fraud_suspected_escalates_to_human(env: Any, monkeypatch: Any) -> None:
    from app.payments import service
    gw = env["gw"]["shop-a"]
    monkeypatch.setattr(service, "_cancel_reason", lambda *a: ("yoo_money", "fraud_suspected"))
    o = order(env)
    p = run("payment_init", order_id=o["order_id"], cart_hash=o["cart_hash"])["result"]
    gw.settle(p["payment_id"], "canceled")
    assert run("payment_finish", order_id=o["order_id"])["result"]["order"]["status"] == "on_hold"
    ex = run("explain_payment_failure", order_id=o["order_id"])["result"]
    assert ex["needs_human"] is True
    r = run("payment_init", order_id=o["order_id"], cart_hash=o["cart_hash"])
    assert r["error"]["code"] == "NEEDS_HUMAN_APPROVAL" and len(gw.created) == 1
    service.release_hold(o["order_id"], "operator")
    assert run("payment_init", order_id=o["order_id"], cart_hash=o["cart_hash"])["ok"]
