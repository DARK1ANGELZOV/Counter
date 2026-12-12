"""Shop cabinet: own key, own data only; refund decisions only for own refunds."""
from __future__ import annotations

import json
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


# ---------------------------------------------------------------- feed health / AI visibility
def test_feed_health_score_formula_and_problems(env: Any) -> None:
    from app.catalog import health
    r = health.report("shop-a")
    assert r["offers"] == 3 and 0 <= r["score"] <= 100
    assert sum(f["points"] for f in r["formula"]) == 100                      # the formula is open and adds up
    codes = {p["code"]: p for p in r["problems"]}
    assert codes["availability"]["count"] == 1                                # a2 has no available=
    assert codes["params"]["count"] == 3                                      # the fixtures have no parameters
    assert all(p["how_to_fix"] for p in r["problems"])
    assert [p["points_back"] for p in r["problems"]] == sorted((p["points_back"] for p in r["problems"]), reverse=True)
    assert 0 < r["coverage"]["availability"] < 1


def test_feed_health_visibility_and_isolation(env: Any) -> None:
    from app.catalog import health
    a, b = health.report("shop-a"), health.report("shop-b")
    types = {t["type"]: t for t in a["visibility"]["types"]}
    assert types["перфоратор"]["my_offers"] == 2 and types["перфоратор"]["in_top"] >= 1
    assert {o["offer_id"] for o in health._rows("shop-b")} == {"b1"}          # only its own offers are analysed
    assert b["offers"] == 1


def test_market_gaps_are_anonymous_and_skip_service_traffic(env: Any) -> None:
    from app.analytics import events as ev
    from app.catalog import health
    for sid in ("s1", "s2"):
        ev.track("search_empty", buyer_id=f"web:{sid}", session_id=sid, query="газонокосилка электрическая")
    ev.track("search_empty", buyer_id="web:s3", session_id="s3", query="позвоните +79991234567")      # looks like a contact
    ev.track("search_empty", buyer_id="bench:x", session_id="b1", query="тестовый запрос бенча")        # service traffic
    gaps = health.market_gaps()
    assert gaps == [{"query": "газонокосилка электрическая", "buyers": 2, "searches": 2}]
    assert "session" not in json.dumps(gaps) and "web:" not in json.dumps(gaps)


def test_shop_health_endpoint_needs_the_shop_key(env: Any) -> None:
    pytest.importorskip("mcp.server.mcpserver")
    from fastapi.testclient import TestClient

    from app.main import app
    from app.merchants import cabinet
    key = cabinet.issue_key("shop-a")
    c = TestClient(app)
    assert c.get("/api/shop/health").status_code == 401
    r = c.get("/api/shop/health", headers={"X-Shop-Key": key})
    assert r.status_code == 200 and r.json()["shop_id"] == "shop-a"


# ---------------------------------------------------------------- one-shop scope (the shop's widget)
def test_scoped_session_sees_and_buys_only_its_shop(env: Any) -> None:
    from app.agents import buyer_agent
    s = buyer_agent.new_session(scope_shop="shop-b")
    assert buyer_agent.load_session(s["session_id"])["scope_shop"] == "shop-b"
    found = tools.run("find_offers", {"query": "перфоратор"}, s["buyer_id"], "ui", "shop-b")["result"]
    assert [g["shop_id"] for g in found["shops"]] == ["shop-b"]
    free = tools.run("find_offers", {"query": "перфоратор"}, s["buyer_id"], "ui")["result"]
    assert {g["shop_id"] for g in free["shops"]} == {"shop-a", "shop-b"}      # without scope nothing changed
    shops = tools.run("list_shops", {}, s["buyer_id"], "ui", "shop-b")["result"]["shops"]
    assert [x["shop_id"] for x in shops] == ["shop-b"]
    # naming another shop is refused in code, whatever the model was told
    bad = tools.run("checkout", {"shop_id": "shop-a", "items": [{"offer_id": "a1", "quantity": 1}]}, s["buyer_id"], "ui", "shop-b")
    assert bad["ok"] is False and bad["error"]["code"] == "POLICY_BLOCKED"
    cmp_ = tools.run("compare_offers", {"items": [{"shop_id": "shop-a", "offer_id": "a1"}, {"shop_id": "shop-b", "offer_id": "b1"}]},
                     s["buyer_id"], "ui", "shop-b")
    assert cmp_["ok"] is False and cmp_["error"]["code"] == "POLICY_BLOCKED"
    ok = tools.run("checkout", {"shop_id": "shop-b", "items": [{"offer_id": "b1", "quantity": 1}]}, s["buyer_id"], "ui", "shop-b")
    assert ok["ok"] is True and ok["result"]["total"] == "7290.00"            # the shop's own price, from the catalog
    # the scope does not leak into the next call of the same thread
    assert {g["shop_id"] for g in tools.run("find_offers", {"query": "перфоратор"}, "web:x", "ui")["result"]["shops"]} == {"shop-a", "shop-b"}


def test_scoped_watch_and_basket_stay_in_the_shop(env: Any) -> None:
    w = tools.run("watch_price", {"offer_id": "b1", "max_price": "6000"}, "web:w9", "agent", "shop-b")
    assert w["ok"] is True and w["result"]["watch"]["shop_id"] == "shop-b"      # shop id was filled from the scope
    plan = tools.run("plan_basket", {"items": [{"query": "перфоратор"}]}, "web:p1", "agent", "shop-b")["result"]
    assert plan["ok_plan"] is True and [g["shop_id"] for g in plan["best"]["groups"]] == ["shop-b"]
    free = tools.run("plan_basket", {"items": [{"query": "перфоратор"}]}, "web:p2", "agent")["result"]
    assert free["best"]["groups"][0]["shop_id"] == "shop-a"                     # without scope the cheaper shop wins


def test_scope_session_api_rejects_unknown_shop(env: Any) -> None:
    pytest.importorskip("mcp.server.mcpserver")
    from fastapi.testclient import TestClient

    from app.main import app
    c = TestClient(app)
    assert c.post("/api/chat/session", json={"shop_scope": "nope"}).status_code == 404
    r = c.post("/api/chat/session", json={"shop_scope": "shop-a"})
    assert r.status_code == 200 and r.json()["scope_shop"] == "shop-a"
