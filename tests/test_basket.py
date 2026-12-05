"""Basket planner: the cheapest split across shops with each shop's delivery counted."""
from __future__ import annotations

from typing import Any

from app.catalog import importer
from app.mcp import tools


def offer(oid: str, name: str, price: str) -> dict[str, Any]:
    return {"offer_id": oid, "name": name, "description": "", "price": price, "currency": "RUB", "url": None,
            "available": 1, "vendor": "V", "category": "C", "params": {}}


def test_planner_weighs_item_prices_against_delivery(env: Any) -> None:
    importer.import_offers("shop-a", [offer("a-t", "Триммер садовый", "4000.00"), offer("a-h", "Шланг поливочный", "1500.00")])
    importer.import_offers("shop-b", [offer("b-t", "Триммер садовый", "3800.00"), offer("b-h", "Шланг поливочный", "1450.00"),
                                      offer("b-g", "Перчатки садовые", "100.00")])
    r = tools.run("plan_basket", {"items": [{"query": "триммер"}, {"query": "шланг"}, {"query": "перчатки"}], "budget": "5000"},
                  "web:planner", "agent")
    assert r["ok"], r
    p = r["result"]
    # gloves exist only in shop-b → shop-b is in every plan; everything in shop-b is also the cheapest
    assert p["best"]["shops"] == 1 and p["best"]["groups"][0]["shop_id"] == "shop-b"
    assert p["best"]["total"] == "5350.00" and p["fits_budget"] is False and p["over_budget_by"] == "350.00"


def test_missing_item_is_reported_not_invented(env: Any) -> None:
    r = tools.run("plan_basket", {"items": [{"query": "перфоратор"}, {"query": "холодильник"}]}, "web:planner", "agent")
    assert r["ok"] and not r["result"]["ok_plan"] and r["result"]["missing"] == ["холодильник"]
