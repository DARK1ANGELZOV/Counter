from __future__ import annotations

from typing import Any

import pytest

from app.catalog.importer import _check_url, parse_yml
from app.errors import ValidationFailed


def test_gateway_uses_only_own_token(env: Any) -> None:
    from app.merchants import registry
    registry._GATEWAY_OVERRIDES.clear()
    ga, gb = registry.gateway_for("shop-a"), registry.gateway_for("shop-b")
    assert ga._token == "token-of-shop-a" and gb._token == "token-of-shop-b"  # type: ignore[attr-defined]
    assert ga.shop_id == "shop-a" and gb.shop_id == "shop-b"  # type: ignore[attr-defined]


def test_token_not_exposed_in_public_shop(env: Any) -> None:
    from app.merchants import registry
    for s in registry.list_shops():
        assert "token-of" not in str(s)


@pytest.mark.parametrize("url", ["http://127.0.0.1/feed", "http://10.0.0.5/x", "file:///etc/passwd",
                                 "http://169.254.169.254/latest", "ftp://x/y"])
def test_feed_ssrf_blocked(url: str) -> None:
    with pytest.raises(ValidationFailed):
        _check_url(url)


def test_yml_parser() -> None:
    data = """<?xml version="1.0"?><yml_catalog><shop><name>X</name><categories><category id="1">C</category>
    </categories><offers><offer id="1" available="true"><name>Товар</name><price>10.5</price><currencyId>RUR</currencyId>
    <categoryId>1</categoryId></offer><offer id="2"><name>Без наличия</name><price>5</price></offer>
    <offer id="3"><name>Плохая цена</name><price>-1</price></offer></offers></shop></yml_catalog>""".encode()
    p = parse_yml(data)
    assert [o["offer_id"] for o in p["offers"]] == ["1", "2"]
    assert p["offers"][0]["currency"] == "RUB" and p["offers"][0]["price"] == "10.50"
    assert p["offers"][1]["available"] is None


def test_xml_bomb_rejected() -> None:
    bomb = b"""<?xml version="1.0"?><!DOCTYPE l [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]><yml_catalog>&b;</yml_catalog>"""
    with pytest.raises(ValidationFailed):
        parse_yml(bomb)


def test_state_machine() -> None:
    from app.errors import InvalidState
    from app.orders import state
    state.check("created", "payment_pending")
    with pytest.raises(InvalidState):
        state.check("created", "paid")
    with pytest.raises(InvalidState):
        state.check("paid", "payment_pending")


# ---------------------------------------------------------------- CSV feeds
CSV_RU = ("Артикул;Название;Цена;Старая цена;Бренд;Категория;В наличии;Самовывоз;Стоимость доставки;Срок доставки;Характеристика: Мощность\n"
          "P-1;Перфоратор Вихрь П-800;7 290,50;8 100;Вихрь;Перфораторы;да;;250;2-3;800 Вт\n"
          "P-2;Бур SDS-plus 8x160;190;;Зубр;Оснастка;0;нет;;;\n"
          "P-3;Без цены;;;;;;;;;\n").encode("cp1251")


def test_csv_feed_russian_headers_cp1251() -> None:
    from app.catalog.importer import parse_feed
    p = parse_feed(CSV_RU)
    assert [o["offer_id"] for o in p["offers"]] == ["P-1", "P-2"] and p["stats"]["format"] == "csv"
    o1, o2 = p["offers"]
    assert o1["price"] == "7290.50" and o1["oldprice"] == "8100.00" and o1["available"] == 1
    assert o1["params"] == {"Мощность": "800 Вт"} and o1["delivery"] == [{"cost": "250.00", "days": "2-3", "order_before": None}]
    assert o2["available"] == 0 and o2["pickup"] is False and o2["vendor"] == "Зубр"
    assert p["stats"]["rejected"] == {"нет цены": 1}


def test_csv_feed_english_tsv_and_stock_counts() -> None:
    from app.catalog.importer import parse_feed
    p = parse_feed(b"sku\tname\tprice\tstock\nA1\tDrill 1\t10.5\t0\nA2\tDrill 2\t20\t14\n")
    assert [(o["offer_id"], o["available"], o["price"]) for o in p["offers"]] == [("A1", 0, "10.50"), ("A2", 1, "20.00")]


def test_csv_feed_rejects_missing_columns_and_duplicate_ids() -> None:
    from app.catalog.importer import parse_feed
    with pytest.raises(ValidationFailed, match="цена"):
        parse_feed("id;name\n1;Товар\n".encode())
    with pytest.raises(ValidationFailed, match="повтор"):
        parse_feed(b"id;name;price\n1;A;10\n1;B;20\n")
    with pytest.raises(ValidationFailed):
        parse_feed(b"id;name;price\n")                                         # only a header


def test_feed_format_is_detected_and_csv_imports_into_the_catalog(env: Any) -> None:
    from app.catalog import importer, search
    p = importer.parse_feed(CSV_RU)
    importer.import_offers("shop-b", p["offers"], p["stats"])
    assert {h["offer_id"] for h in search.search("перфоратор", shop_id="shop-b")} == {"P-1"}
    yml = b"<yml_catalog><shop><name>x</name><offers/></shop></yml_catalog>"
    assert importer.parse_feed(yml)["stats"]["format"] == "yml"
