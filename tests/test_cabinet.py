"""Shop cabinet: own key, own data only; refund decisions only for own refunds."""
from __future__ import annotations

from typing import Any

import pytest

from app.mcp import tools
from app.merchants import cabinet


def test_cabinet_isolation(env: Any) -> None:
    ka, kb = cabinet.issue_key("shop-a"), cabinet.issue_key("shop-b")
    assert cabinet.shop_by_key(ka) == "shop-a" and cabinet.shop_by_key(kb) == "shop-b"
    assert cabinet.shop_by_key("shop_wrong") is None and cabinet.shop_by_key(None) is None
    assert cabinet.shop_by_key(cabinet.issue_key("shop-a")) == "shop-a" and cabinet.shop_by_key(ka) is None  # reissue revokes
    co = tools.run("checkout", {"shop_id": "shop-a", "items": [{"offer_id": "a1", "quantity": 1}]}, "web:cab", "test")["result"]
    assert [o["order_id"] for o in cabinet.orders("shop-a")] == [co["order_id"]] and cabinet.orders("shop-b") == []
    assert "cart_hash" not in cabinet.orders("shop-a")[0]
    tools.run("watch_price", {"shop_id": "shop-a", "offer_id": "a1", "max_price": "6000"}, "web:w1", "agent")
    tools.run("watch_price", {"shop_id": "shop-a", "offer_id": "a1", "max_price": "5500", "quantity": 2}, "web:w2", "agent")
    d = cabinet.demand("shop-a")
    assert d[0]["buyers"] == 2 and d[0]["units"] == 3 and d[0]["target_max"] == "6000.00" and cabinet.demand("shop-b") == []


def test_cabinet_http_refund_only_own(env: Any) -> None:
    pytest.importorskip("mcp.server.mcpserver")
    from fastapi.testclient import TestClient

    from app import main
    from app.payments import refunds
    gw = env["gw"]["shop-a"]
    co = tools.run("checkout", {"shop_id": "shop-a", "items": [{"offer_id": "a1", "quantity": 1}]}, "web:cab2", "test")["result"]
    p = tools.run("payment_init", {"order_id": co["order_id"], "cart_hash": co["cart_hash"]}, "web:cab2", "test")["result"]
    gw.settle(p["payment_id"], "succeeded")
    tools.run("payment_finish", {"order_id": co["order_id"]}, "web:cab2", "test")
    rq = refunds.request(co["order_id"], "web:cab2", None, "не подошёл")
    c = TestClient(main.app)
    kb = cabinet.issue_key("shop-b")
    assert c.post(f"/api/shop/refunds/{rq['id']}/approve", json={}, headers={"X-Shop-Key": kb}).status_code == 404
    assert c.get("/api/shop/me").status_code == 401
    ka = cabinet.issue_key("shop-a")
    r = c.post(f"/api/shop/refunds/{rq['id']}/approve", json={}, headers={"X-Shop-Key": ka})
    assert r.status_code == 200 and r.json()["status"] in ("succeeded", "pending")
