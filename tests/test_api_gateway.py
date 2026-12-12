"""YooKassa REST API mode: the buyer's payment method (SberPay, T-Pay, СБП…) reaches YooKassa as payment_method_data,
the amount is still the server's mandate, a method the shop does not accept is refused, writes carry an Idempotence-Key."""
from __future__ import annotations

import json
from typing import Any

import httpx
import pytest


@pytest.fixture()
def api_shop(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    from app import db
    from app.catalog import importer
    from app.payments import api_gateway
    from app.security import crypto
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if req.url.path.endswith("/me"):
            return httpx.Response(200, json={"account_id": "100500", "test": True, "payment_methods": ["bank_card", "sbp", "sberbank"]})
        if req.method == "POST" and req.url.path.endswith("/payments"):
            body = json.loads(req.content)
            if (body.get("payment_method_data") or {}).get("type") == "tinkoff_bank":
                return httpx.Response(400, json={"type": "error", "code": "invalid_request", "description": "Payment method is not available"})
            return httpx.Response(200, json={"id": "2f-api-1", "status": "pending", "amount": body["amount"],
                                             "confirmation": {"type": "redirect", "confirmation_url": "https://yoomoney.ru/checkout/payments/v2/contract?orderId=2f"}})
        if req.url.path.endswith("/payments/2f-api-1"):
            return httpx.Response(200, json={"id": "2f-api-1", "status": "succeeded", "paid": True, "amount": {"value": "6490.00", "currency": "RUB"}})
        return httpx.Response(404, json={"type": "error", "code": "not_found"})
    monkeypatch.setattr(api_gateway, "TRANSPORT", httpx.MockTransport(handler))
    with db.connect() as conn:
        conn.execute("INSERT INTO shops(shop_id,name,feed_url,payment_mode,gateway,api_shop_id,api_secret_enc,status,created_at,pickup_json,"
                     "payment_methods_json) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     ("shop-api", "API SHOP", "https://x/f.yml", "yookassa_mcp", "api", "100500", crypto.encrypt("test_secret"),
                      "active", 0, '{"address": "test"}', '["bank_card","sbp","sberbank"]'))
    importer.import_offers("shop-api", [{"offer_id": "p1", "name": "Перфоратор Апи", "description": "", "price": "6490.00",
                                         "currency": "RUB", "url": None, "available": 1, "vendor": "A", "category": "Перфораторы", "params": {}}])
    return {"seen": seen}


def _order(buyer: str) -> dict[str, Any]:
    from app.mcp import tools
    co = tools.run("checkout", {"shop_id": "shop-api", "items": [{"offer_id": "p1", "quantity": 1}], "fulfillment": "pickup"}, buyer, "ui")
    assert co["ok"], co
    return co["result"]


def test_shop_reads_as_api_mode_with_declared_methods(api_shop: dict[str, Any]) -> None:
    from app.merchants import registry
    shop = next(s for s in registry.list_shops() if s["shop_id"] == "shop-api")
    assert shop["payment_mode"] == "yookassa_api" and shop["choose_method"] and shop["payment_methods"] == ["bank_card", "sbp", "sberbank"]


def test_buyer_method_goes_to_yookassa_with_server_amount(api_shop: dict[str, Any]) -> None:
    from app.mcp import tools
    co = _order("web:api1")
    r = tools.run("pay", {"order_id": co["order_id"], "cart_hash": co["cart_hash"], "payment_method": "sbp"}, "web:api1", "ui")
    assert r["ok"], r
    assert r["result"]["confirmation_url"].startswith("https://yoomoney.ru/")
    req = api_shop["seen"][-1]
    body = json.loads(req.content)
    assert body["payment_method_data"] == {"type": "sbp"} and body["amount"]["value"] == co["total"]
    assert req.headers.get("Idempotence-Key") and req.headers["Authorization"].startswith("Basic ")
    fin = tools.run("payment_finish", {"order_id": co["order_id"]}, "web:api1", "ui")
    assert fin["ok"] and fin["result"]["order"]["status"] == "paid", fin


def test_method_the_shop_does_not_accept_is_refused(api_shop: dict[str, Any]) -> None:
    from app.mcp import tools
    co = _order("web:api2")
    r = tools.run("pay", {"order_id": co["order_id"], "cart_hash": co["cart_hash"], "payment_method": "tinkoff_bank"}, "web:api2", "ui")
    assert not r["ok"] and "не принимает" in r["error"]["message"]
    assert not any(q.method == "POST" for q in api_shop["seen"])   # refused before any call to YooKassa


def test_agents_cannot_choose_amount_or_method(api_shop: dict[str, Any]) -> None:
    from app.mcp import tools
    co = _order("web:api3")
    r = tools.run("payment_init", {"order_id": co["order_id"], "cart_hash": co["cart_hash"], "payment_method": "sbp"}, "web:api3", "agent")
    assert not r["ok"] and r["error"]["code"] == "INVALID_ARGUMENTS"
