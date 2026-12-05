"""Price check of products seen on other sites (browser extension backend)."""
from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from app import db
from app.catalog import importer, match


def offer(oid: str, name: str, price: str, available: int | None = 1, vendor: str | None = None) -> dict[str, Any]:
    return {"offer_id": oid, "name": name, "description": "", "price": price, "currency": "RUB", "url": None,
            "available": available, "vendor": vendor, "category": "Инструмент", "params": {}}


@pytest.fixture()
def cat(env: Any) -> None:
    importer.import_offers("shop-a", [
        offer("p-100", "Перфоратор Вихрь П-800 SDS-plus", "6490.00", 1, "Вихрь"),
        offer("p-101", "Перфоратор Зубр ЗП-26-900 SDS-plus", "8990.00", 1, "Зубр"),
        offer("p-103", "Перфоратор аккумуляторный Вихрь ПА-18", "9450.00", 0, "Вихрь"),
        offer("p-102", "Перфоратор Макита HR2470 SDS-plus", "13990.00", 1, "Makita"),
        offer("b-300", "Бур SDS-plus 8×160 мм по бетону", "190.00", 1, "Зубр"),
    ])
    importer.import_offers("shop-b", [
        offer("SD-3", "Перфоратор Вихрь П-800 SDS-plus", "6190.00", None, "Вихрь"),
        offer("SD-1", "Перфоратор Интерскол П-26/800ЭР", "7290.00", 1, "Интерскол"),
    ])


def check(name: str, price: str, cur: str = "RUB") -> dict[str, Any]:
    return match.check(name, Decimal(price), cur)


def test_same_model_written_differently_is_found_cheaper(cat: None) -> None:
    r = check("ПЕРФОРАТОР ВИХРЬ П‑800, SDS+, 800 Вт, 2.6 Дж", "6990")
    assert r["level"] == "exact"
    assert r["verdict"]["code"] == "cheaper_in_prilavok" and r["verdict"]["saving"] == "800.00"
    assert r["exact"][0]["shop_name"] == "SHOP-B" and r["exact"][0]["price"] == "6190.00"
    assert "6 190 ₽" in r["verdict"]["text"] and "800 ₽" in r["verdict"]["text"]
    assert "2 магазина, 7 товаров" in r["scope"]


def test_cheaper_on_the_site(cat: None) -> None:
    r = check("Перфоратор Вихрь П-800", "5500")
    assert r["verdict"]["code"] == "cheaper_here"


def test_small_difference_is_same_price(cat: None) -> None:
    assert check("Перфоратор Вихрь П-800", "6220")["verdict"]["code"] == "same_price"  # within 1 % / 20 ₽


def test_latin_brand_and_spaced_code(cat: None) -> None:
    r = check("Перфоратор Makita HR 2470", "15990")
    assert r["level"] == "exact" and r["exact"][0]["offer_id"] == "p-102"
    assert r["verdict"]["code"] == "cheaper_in_prilavok"


def test_modification_suffix_is_flagged(cat: None) -> None:
    r = check("ЗУБР ЗП-26-900ЭК перфоратор в кейсе", "9990")
    assert r["level"] == "exact" and r["exact"][0]["variant"] is True
    assert "модификация" in r["verdict"]["text"]


def test_other_model_same_brand_is_not_exact(cat: None) -> None:
    r = check("Перфоратор Вихрь П-1200К", "7500")
    assert r["level"] == "similar" and r["exact"] == []
    assert r["verdict"]["code"] == "similar_only" and r["similar"]["position"] == "within"


def test_exact_only_out_of_stock(cat: None) -> None:
    r = check("Перфоратор аккумуляторный Вихрь ПА-18", "9000")
    assert r["verdict"]["code"] == "exact_out_of_stock"


def test_unknown_brand_similar_position(cat: None) -> None:
    r = check("Перфоратор DeWalt D25133K", "4000")
    assert r["level"] == "similar" and r["similar"]["position"] == "below"


def test_bit_size_code_matches(cat: None) -> None:
    r = check("Бур по бетону SDS+ 8 x 160", "250")
    assert r["level"] == "exact" and r["exact"][0]["offer_id"] == "b-300"


def test_unrelated_product(cat: None) -> None:
    r = check("Холодильник Samsung RB37", "45000")
    assert r["level"] == "none" and r["verdict"]["code"] == "no_match"


def test_non_rub_is_not_compared(cat: None) -> None:
    assert check("Перфоратор Вихрь П-800", "70", "USD")["verdict"]["code"] == "unsupported_currency"


def test_disabled_shop_is_not_used(cat: None) -> None:
    with db.connect() as conn:
        conn.execute("UPDATE shops SET status='disabled' WHERE shop_id='shop-b'")
    r = check("Перфоратор Вихрь П-800", "6990")
    assert r["exact"][0]["shop_id"] == "shop-a" and r["verdict"]["saving"] == "500.00"


def test_api_contract_rate_limit_and_privacy(cat: None) -> None:
    pytest.importorskip("mcp.server.mcpserver")
    from fastapi.testclient import TestClient

    from app import main
    from app.security import ratelimit
    c = TestClient(main.app)
    ratelimit.reset_all()
    r = c.post("/api/ext/check", json={"name": "Перфоратор Вихрь П-800", "price": 6990})
    assert r.status_code == 200 and r.json()["verdict"]["code"] == "cheaper_in_prilavok"
    # the page address is not part of the contract and is rejected, so it can never be stored
    assert c.post("/api/ext/check", json={"name": "Перфоратор", "price": 1, "url": "https://x"}).status_code == 422
    with db.connect() as conn:
        props = [r[0] for r in conn.execute("SELECT props_json FROM events WHERE name='ext_price_checked'")]
    assert props and all("http" not in p and "url" not in p for p in props)
    for _ in range(ratelimit.LIMITS["ext_check"].limit):
        c.post("/api/ext/check", json={"name": "Перфоратор Вихрь П-800", "price": 6990})
    assert c.post("/api/ext/check", json={"name": "Перфоратор Вихрь П-800", "price": 6990}).status_code == 429
    ratelimit.reset_all()


def test_test_traffic_header_is_service_data(cat: None) -> None:
    pytest.importorskip("mcp.server.mcpserver")
    from fastapi.testclient import TestClient

    from app import main
    from app.agents import buyer_agent
    from app.security import ratelimit
    c = TestClient(main.app)
    ratelimit.reset_all()
    h = {"X-Prilavok-Test": "1"}
    assert c.post("/api/ext/check", json={"name": "Перфоратор Вихрь П-800", "price": 6990}, headers=h).status_code == 200
    sid = c.post("/api/chat/session", headers=h).json()["session_id"]
    assert buyer_agent.load_session(sid)["buyer_id"].startswith("bench:e2e:")
    plain = c.post("/api/chat/session").json()["session_id"]
    assert buyer_agent.load_session(plain)["buyer_id"].startswith("web:")
    with db.connect() as conn:
        buyers = [r[0] for r in conn.execute("SELECT buyer_id FROM events WHERE name='ext_price_checked'")]
    assert buyers == ["bench:e2e:"]
    from app.analytics import metrics
    assert metrics.compute()["extension"]["checks"] == 0
