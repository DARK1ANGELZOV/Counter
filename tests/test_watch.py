"""Поручения: the agent watches prices on its own; money moves only inside the buyer's signed mandate."""
from __future__ import annotations

import copy
from typing import Any

from app.catalog import importer
from app.mcp import tools
from app.orders import watch

BUYER = "web:watcher"


def run(name: str, channel: str = "test", buyer: str = BUYER, **a: Any) -> dict[str, Any]:
    return tools.run(name, a, buyer, channel)


def set_price(offer_id: str, price: str) -> None:
    import conftest
    offers = copy.deepcopy(conftest.OFFERS_A)
    for o in offers:
        if o["offer_id"] == offer_id:
            o["price"] = price
    importer.import_offers("shop-a", offers)


def saved_card(env: Any) -> int:
    gw = env["gw"]["shop-a"]
    co = run("checkout", shop_id="shop-a", items=[{"offer_id": "a2", "quantity": 1}])["result"]
    p = run("pay", order_id=co["order_id"], cart_hash=co["cart_hash"], save_card=True)["result"]
    gw.settle(p["payment_id"], "succeeded")
    run("payment_finish", order_id=co["order_id"])
    return int(run("saved_methods")["result"]["saved"][0]["id"])


def test_agent_creates_notify_watch_and_it_fires_when_price_drops(env: Any) -> None:
    r = run("watch_price", channel="agent", shop_id="shop-a", offer_id="a1", max_price="6000")
    assert r["ok"] and r["result"]["watch"]["status"] == "active" and not r["result"]["watch"]["auto"]
    assert watch.check_all()["fired"] == 0
    set_price("a1", "5900.00")
    assert watch.check_all()["fired"] == 1
    w = run("my_watches", channel="agent")["result"]["watches"][0]
    assert w["status"] == "ready" and w["order_id"]
    o = run("order_status", order_id=w["order_id"])["result"]
    assert o["status"] == "created" and o["total"] == "5900.00"  # fixed, waiting for the buyer: no payment was created
    assert env["gw"]["shop-a"].created == []


def test_agent_can_not_create_auto_purchase(env: Any) -> None:
    r = run("watch_price", channel="agent", shop_id="shop-a", offer_id="a1", max_price="6000", auto_saved_id=1)
    assert not r["ok"] and r["error"]["code"] == "INVALID_ARGUMENTS"
    r2 = run("watch_price_auto", channel="agent", shop_id="shop-a", offer_id="a1", max_price="6000", auto_saved_id=1)
    assert not r2["ok"] and r2["error"]["code"] == "UNKNOWN_TOOL"


def test_buyer_mandate_buys_automatically_within_limit(env: Any) -> None:
    card = saved_card(env)
    gw = env["gw"]["shop-a"]
    n0 = len(gw.created)
    r = run("watch_price_auto", shop_id="shop-a", offer_id="a1", max_price="6000", quantity=1, auto_saved_id=card)
    assert r["ok"] and r["result"]["watch"]["auto"]
    set_price("a1", "5990.00")
    watch.check_all()
    w = watch.list_for(BUYER)[0]
    assert w["status"] == "bought", w
    assert len(gw.created) == n0 + 1 and gw.created[-1]["payment_method_id"]
    assert gw.created[-1]["amount"]["value"] == "5990.00"
    assert watch.check_all()["checked"] == 0  # fires once


def test_mandate_never_exceeds_signed_amount(env: Any, monkeypatch: Any) -> None:
    card = saved_card(env)
    gw = env["gw"]["shop-a"]
    run("watch_price_auto", shop_id="shop-a", offer_id="a1", max_price="6000", auto_saved_id=card)
    from app.orders import checkout as orders
    real = orders.checkout

    def with_delivery_fee(**kw: Any) -> dict[str, Any]:
        o = real(**kw)
        o["total"] = "6250.00"  # e.g. the shop started charging for pickup
        return o
    monkeypatch.setattr(orders, "checkout", with_delivery_fee)
    n0 = len(gw.created)
    set_price("a1", "5990.00")
    watch.check_all()
    w = watch.list_for(BUYER)[0]
    assert w["status"] == "needs_action" and "больше лимита" in w["note"] and len(gw.created) == n0


def test_auto_purchase_needs_exact_product_and_own_card(env: Any) -> None:
    card = saved_card(env)
    r = run("watch_price_auto", query="перфоратор", max_price="6000", auto_saved_id=card)
    assert not r["ok"] and "конкретного товара" in r["error"]["message"]
    r2 = run("watch_price_auto", buyer="web:other", shop_id="shop-a", offer_id="a1", max_price="6000", auto_saved_id=card)
    assert not r2["ok"] and r2["error"]["code"] == "NOT_FOUND"


def test_query_watch_cancel_and_expiry(env: Any) -> None:
    w = run("watch_price", channel="agent", query="перфоратор", max_price="100")["result"]["watch"]
    assert run("cancel_watch", channel="agent", watch_id=w["id"])["result"]["watch"]["status"] == "cancelled"
    w2 = run("watch_price", channel="agent", query="перфоратор", max_price="100")["result"]["watch"]
    from app.db import connect
    with connect() as conn:
        conn.execute("UPDATE watches SET expires_at=1 WHERE id=?", (w2["id"],))
    watch.check_all()
    assert watch.get(BUYER, w2["id"])["status"] == "expired"


def test_concurrent_checks_fire_a_mandate_once(env: Any, monkeypatch: Any) -> None:
    """The worker tick and a manual run may check the same поручение at the same moment: one order, one charge."""
    import threading
    import time as _time

    from app import db
    card = saved_card(env)
    gw = env["gw"]["shop-a"]
    n0 = len(gw.created)
    wid = run("watch_price_auto", shop_id="shop-a", offer_id="a1", max_price="6000", quantity=1,
              auto_saved_id=card)["result"]["watch"]["id"]
    set_price("a1", "5990.00")
    real = watch._candidate
    barrier = threading.Barrier(2)

    def slow_candidate(w: dict[str, Any]) -> dict[str, Any] | None:
        c = real(w)
        barrier.wait(timeout=5)  # both threads have read «active» and found the price before either fires
        _time.sleep(0.05)
        return c
    monkeypatch.setattr(watch, "_candidate", slow_candidate)
    monkeypatch.setattr("app.tg.watch_event", lambda w: None)
    ts = [threading.Thread(target=watch.check, args=(wid,)) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(10)
    with db.connect() as conn:
        orders = conn.execute("SELECT COUNT(*) FROM orders WHERE channel='watch' AND buyer_id=?", (BUYER,)).fetchone()[0]
    assert orders == 1 and len(gw.created) == n0 + 1
    assert watch.list_for(BUYER)[0]["status"] == "bought"
