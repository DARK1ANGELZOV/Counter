"""Place-aware search: «рядом с Сипайлово» → distance to each shop's pickup point; brand aliases from speech."""
from __future__ import annotations

import json
from typing import Any

import pytest

from app import db, geo
from app.catalog import importer
from app.mcp import tools

PLACES = {  # approximate coordinates of Ufa districts (test data, no network)
    "уфа, сипайлово": (54.7712, 56.0560), "сипайлово, уфа": (54.7712, 56.0560),
    "черниковка, уфа": (54.8240, 56.0670),
}


@pytest.fixture()
def fake_map(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    asked: list[str] = []

    def fetch(q: str) -> dict[str, Any] | None:
        asked.append(q)
        k = geo._key(q)
        if k in PLACES:
            return {"lat": PLACES[k][0], "lon": PLACES[k][1], "display": q}
        return {}
    monkeypatch.setattr(geo, "_fetch", fetch)
    return asked


@pytest.fixture()
def ufa(env: Any) -> None:
    importer.import_offers("shop-a", [{"offer_id": "dw1", "name": "Перфоратор DeWalt D25133K SDS-plus", "description": "",
                                       "price": "12490.00", "currency": "RUB", "url": None, "available": 1,
                                       "vendor": "DeWalt", "category": "П", "params": {}}])
    importer.import_offers("shop-b", [{"offer_id": "dw2", "name": "Перфоратор DeWalt D25133K", "description": "",
                                       "price": "11990.00", "currency": "RUB", "url": None, "available": 1,
                                       "vendor": "DeWalt", "category": "П", "params": {}}])
    with db.connect() as conn:
        conn.execute("UPDATE shops SET pickup_json=? WHERE shop_id='shop-a'",
                     (json.dumps({"address": "Сипайлово (демо)", "geo_query": "Сипайлово, Уфа"}),))
        conn.execute("UPDATE shops SET pickup_json=? WHERE shop_id='shop-b'",
                     (json.dumps({"address": "Черниковка (демо)", "geo_query": "Черниковка, Уфа"}),))


def find(**a: Any) -> dict[str, Any]:
    r = tools.run("find_offers", a, "web:geo", "test")
    assert r["ok"], r
    return r["result"]


def test_spoken_brand_finds_latin_name(ufa: None) -> None:
    for q in ("перфоратор девольт", "перфоратор деволт", "перфоратор DeWalt"):
        names = [o["name"] for g in find(query=q)["shops"] for o in g["offers"]]
        assert len(names) == 2, (q, names)


def test_distance_to_pickup_points(ufa: None, fake_map: list[str]) -> None:
    r = find(query="перфоратор девольт", near="Уфа, Сипайлова")   # speech-recognition ending «-а»
    assert r["near"]["found"] is True
    assert fake_map[:2] == ["Уфа, Сипайлова", "Уфа, Сипайлово"]  # retried with the normalized ending
    by_shop = {g["shop_id"]: g for g in r["shops"]}
    assert by_shop["shop-a"]["pickup_distance_km"] == 0.0
    assert 5.5 < by_shop["shop-b"]["pickup_distance_km"] < 6.5
    o = by_shop["shop-b"]["offers"][0]
    assert o["price"] == "11990.00" and o["pickup_address"] == "Черниковка (демо)"
    assert "не всего рынка" in r["scope"]


def test_geocoding_is_cached(ufa: None, fake_map: list[str]) -> None:
    find(query="перфоратор", near="Уфа, Сипайлово")
    n = len(fake_map)
    find(query="перфоратор", near="Уфа, Сипайлово")
    assert len(fake_map) == n  # second time from SQLite, no request to the map


def test_unknown_place_is_reported_not_invented(ufa: None, fake_map: list[str]) -> None:
    r = find(query="перфоратор", near="Нигделандия")
    assert r["near"]["found"] is False and "не найдено" in r["near"]["note"]
    assert all("pickup_distance_km" not in o for g in r["shops"] for o in g["offers"])


def test_map_down_does_not_break_search(ufa: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(geo, "_fetch", lambda q: None)
    r = find(query="перфоратор девольт", near="Уфа, Сипайлово")
    assert r["total_offers"] == 2 and r["near"]["found"] is False


def test_organisation_is_not_a_place(env: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    class R:
        status_code = 200

        def __init__(self, data: list[dict[str, Any]]) -> None:
            self.data = data

        def json(self) -> list[dict[str, Any]]:
            return self.data
    answers = {"Уфу": [{"lat": "47.2", "lon": "39.6", "category": "amenity", "display_name": "Южный федеральный университет"}],
               "Уфа": [{"lat": "54.73", "lon": "55.95", "category": "boundary", "display_name": "Уфа"}]}
    monkeypatch.setattr(geo.httpx, "get", lambda url, params, headers, timeout: R(answers.get(params["q"], [])))
    monkeypatch.setattr(geo.time, "sleep", lambda s: None)
    g = geo.geocode("Уфу")
    assert g is not None and g["display"] == "Уфа" and round(g["lat"]) == 55


def test_area_name_does_not_match_a_building(env: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    class R:
        status_code = 200

        def __init__(self, data: list[dict[str, Any]]) -> None:
            self.data = data

        def json(self) -> list[dict[str, Any]]:
            return self.data
    answers = {"Уфе": [{"lat": "54.69", "lon": "55.82", "category": "building", "display_name": "Отдел полиции по г. Уфе"}],
               "Уфа": [{"lat": "54.73", "lon": "55.95", "category": "boundary", "display_name": "Уфа"}],
               "ул. Ленина, 5, Уфа": [{"lat": "54.72", "lon": "55.94", "category": "building", "display_name": "Ленина 5"}]}
    monkeypatch.setattr(geo.httpx, "get", lambda url, params, headers, timeout: R(answers.get(params["q"], [])))
    monkeypatch.setattr(geo.time, "sleep", lambda s: None)
    assert geo.geocode("Уфе")["display"] == "Уфа"                      # area name: only towns/districts/regions
    assert geo.geocode("ул. Ленина, 5, Уфа")["display"] == "Ленина 5"  # address: buildings and streets are fine


def test_noise_words_from_speech_do_not_widen_search(ufa: None) -> None:
    importer.import_offers("shop-a", [{"offer_id": "b1", "name": "Бур SDS-plus 8×160 мм", "description": "Для перфораторов SDS-plus",
                                       "price": "190.00", "currency": "RUB", "url": None, "available": 1, "vendor": "Зубр",
                                       "category": "О", "params": {}}])
    names = [o["name"] for g in find(query="знайди перфоратор DeWalt пожалуйста")["shops"] for o in g["offers"]]
    assert names == ["Перфоратор DeWalt D25133K"]  # not the 190 ₽ drill bit that mentions «перфоратор»
