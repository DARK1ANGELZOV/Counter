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
