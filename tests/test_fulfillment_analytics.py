"""Fulfillment in the payment mandate, comparison, import quality stats and product analytics."""
from __future__ import annotations

import json
from typing import Any

from app import db
from app.mcp import tools

BUYER = "web:bob"
DELIVERY = '[{"cost": "390.00", "days": "1-2"}, {"cost": "250.00", "days": "3-5"}]'


def run(name: str, buyer: str = BUYER, channel: str = "test", **a: Any) -> dict[str, Any]:
    return tools.run(name, a, buyer, channel)


def with_delivery(offer: str = "a1", oldprice: str | None = None) -> None:
    with db.connect() as conn:
        conn.execute("UPDATE offers SET delivery_json=?, oldprice=? WHERE offer_id=?", (DELIVERY, oldprice, offer))


def test_delivery_requires_address(env: Any) -> None:
    with_delivery()
    r = run("checkout", shop_id="shop-a", items=[{"offer_id": "a1"}], fulfillment="delivery")
    assert not r["ok"] and r["error"]["code"] == "VALIDATION_FAILED"


def test_delivery_cost_is_in_amount_and_hash(env: Any) -> None:
    with_delivery()
    pick = run("checkout", shop_id="shop-a", items=[{"offer_id": "a1"}])["result"]
    dlv = run("checkout", shop_id="shop-a", items=[{"offer_id": "a1"}], fulfillment="delivery",
              address="Москва, ул. Тестовая, 1")["result"]
    assert pick["total"] == "6490.00" and pick["delivery_cost"] == "0.00"
    # cheapest delivery rule from the feed is used, never an invented one
    assert dlv["delivery_cost"] == "250.00" and dlv["total"] == "6740.00"
    p = run("payment_init", order_id=dlv["order_id"], cart_hash=dlv["cart_hash"])
    assert p["ok"] and p["result"]["amount"] == "6740.00"
    assert env["gw"]["shop-a"].created[-1]["amount"]["value"] == "6740.00"


def test_delivery_unavailable_without_feed_rules(env: Any) -> None:
    r = run("checkout", shop_id="shop-a", items=[{"offer_id": "a1"}], fulfillment="delivery", address="Москва, 1")
    assert not r["ok"]


def test_tampered_fulfillment_blocks_payment(env: Any) -> None:
    with_delivery()
    o = run("checkout", shop_id="shop-a", items=[{"offer_id": "a1"}], fulfillment="delivery",
            address="Москва, ул. Тестовая, 1")["result"]
    with db.connect() as conn:  # someone silently drops delivery cost after the buyer agreed
        conn.execute("UPDATE orders SET delivery_cost='0.00', total='6490.00' WHERE order_id=?", (o["order_id"],))
    p = run("payment_init", order_id=o["order_id"], cart_hash=o["cart_hash"])
    assert not p["ok"] and p["error"]["code"] == "MANDATE_VIOLATION"
    assert env["gw"]["shop-a"].created == []


def test_compare_never_picks_out_of_stock(env: Any) -> None:
    r = run("compare_offers", items=[{"shop_id": "shop-a", "offer_id": "a3"}, {"shop_id": "shop-a", "offer_id": "a1"},
                                     {"shop_id": "shop-b", "offer_id": "b1"}])
    assert r["ok"]
    assert r["result"]["best"]["offer_id"] == "a1"  # a3 is cheaper but out of stock
    assert r["result"]["saving_vs_most_expensive"] == "2290.00"


def test_compare_needs_two_offers(env: Any) -> None:
    r = run("compare_offers", items=[{"shop_id": "shop-a", "offer_id": "a1"}])
    assert not r["ok"] and r["error"]["code"] == "INVALID_ARGUMENTS"


def test_discount_from_feed_oldprice(env: Any) -> None:
    with_delivery(oldprice="7490.00")
    hit = run("find_offers", query="перфоратор Альфа")["result"]["shops"][0]["offers"][0]
    assert hit["oldprice"] == "7490.00" and hit["discount_pct"] == 13
    o = run("checkout", shop_id="shop-a", items=[{"offer_id": "a1", "quantity": 2}])["result"]
    assert o["discount"] == "2000.00" and o["total"] == "12980.00"  # paid amount is the current price


def test_find_offers_has_relevance_rank(env: Any) -> None:
    shops = run("find_offers", query="перфоратор")["result"]["shops"]
    ranks = sorted(o["relevance_rank"] for g in shops for o in g["offers"])
    assert ranks == list(range(1, len(ranks) + 1))


def test_import_quality_stats() -> None:
    from app.catalog import importer
    yml = b"""<?xml version="1.0" encoding="UTF-8"?><yml_catalog date="2026-12-01"><shop><name>T</name>
    <currencies><currency id="RUB" rate="1"/></currencies><categories><category id="1">X</category></categories>
    <delivery-options><option cost="300" days="2"/></delivery-options>
    <offers>
      <offer id="1" available="true"><name>Good</name><price>100</price><oldprice>120</oldprice><currencyId>RUB</currencyId>
        <categoryId>1</categoryId><description>d</description></offer>
      <offer id="2" available="true"><name>No price</name><currencyId>RUB</currencyId><categoryId>1</categoryId></offer>
      <offer id="3"><name>Cheap</name><price>50</price><oldprice>40</oldprice><currencyId>RUB</currencyId><categoryId>1</categoryId></offer>
    </offers></shop></yml_catalog>"""
    parsed = importer.parse_yml(yml)
    st = parsed["stats"]
    assert st["in_feed"] == 3 and st["accepted"] == 2
    assert st["rejected"] == {"нет цены": 1}
    assert st["coverage"]["discount"] == 0.5  # oldprice <= price is ignored, not treated as a discount
    by_id = {o["offer_id"]: o for o in parsed["offers"]}
    assert by_id["3"].get("oldprice") is None


def test_new_session_after_migrations(env: Any) -> None:
    from app.agents import buyer_agent
    s = buyer_agent.new_session()
    assert buyer_agent.load_session(s["session_id"])["buyer_id"] == s["buyer_id"]


def test_events_record_channel_and_exclude_service_buyers(env: Any) -> None:
    from app.analytics import metrics
    run("checkout", buyer="web:s_real", channel="ui", shop_id="shop-a", items=[{"offer_id": "a1"}])
    run("checkout", buyer="bench:s_bot", channel="ui", shop_id="shop-a", items=[{"offer_id": "a1"}])
    with db.connect() as conn:
        rows = conn.execute("SELECT buyer_id, channel, props_json FROM events WHERE name='checkout_created'").fetchall()
    assert {r[0] for r in rows} == {"web:s_real", "bench:s_bot"}
    assert all(r[1] == "web_ui" for r in rows)
    assert json.loads(rows[0][2])["total"] == "6490.00"
    m = metrics.compute()
    assert m["per_channel"] == {"web_ui": {"orders": 1, "paid": 0}}  # bench buyer is not counted


def test_test_channel_writes_no_analytics(env: Any) -> None:
    run("find_offers", query="перфоратор")
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0
