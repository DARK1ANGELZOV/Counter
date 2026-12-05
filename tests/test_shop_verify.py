"""Shop isolation checks (the 5 checks run after connecting a shop)."""
from __future__ import annotations

from typing import Any

import pytest

from app.catalog import importer
from app.merchants import registry, verify

OFFERS_B = [{"offer_id": "b1", "name": "Перфоратор Бета", "description": "для бетона", "price": "7290.00",
             "currency": "RUB", "url": None, "available": 1, "vendor": "B", "category": "Перфораторы", "params": {}}]


def test_distinct_catalogs_pass(env: Any) -> None:
    r = verify.run_checks("shop-a")
    assert r["passed"], r["checks"]
    assert len(r["checks"]) == 5


def test_shared_offer_ids_are_not_a_leak(env: Any) -> None:
    # two shops on the same feed: offer "a1" exists in both, at different prices
    importer.import_offers("shop-a", [{"offer_id": "a1", "name": "Перфоратор Альфа", "description": "", "price": "6490.00",
                                       "currency": "RUB", "url": None, "available": 1, "vendor": "A", "category": "П",
                                       "params": {}}])
    importer.import_offers("shop-b", [*OFFERS_B, {"offer_id": "a1", "name": "Перфоратор Альфа", "description": "",
                                                  "price": "7000.00", "currency": "RUB", "url": None, "available": 1,
                                                  "vendor": "A", "category": "П", "params": {}}])
    r = verify.run_checks("shop-a")
    assert r["passed"], r["checks"]
    iso = r["checks"][-1]
    assert "собственному каталогу" in iso["detail"]


def test_payment_visible_through_other_shop_is_caught(env: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    # simulate a real leak: every shop's connection can read shop-a's payments
    leaky = registry._GATEWAY_OVERRIDES["shop-a"]
    real = registry.gateway_for
    monkeypatch.setattr(registry, "gateway_for", lambda sid: leaky if sid == "shop-b" else real(sid))
    r = verify.run_checks("shop-a")
    assert not r["passed"]
    assert "платёж виден" in r["checks"][-1]["error"]
