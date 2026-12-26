"""app/recs: recommendations are built from facts, respect the filters and work without any traffic statistics."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

FEEDS = Path(__file__).resolve().parents[1] / "demo_feeds"


@pytest.fixture()
def shop(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("PRILAVOK_DB_PATH", str(tmp_path / "t.db"))
    from app.config import get_settings
    get_settings.cache_clear()
    from app import db
    from app.catalog import importer
    from app.recs import engine
    db.init_db()
    for f in sorted(FEEDS.glob("*.yml")):
        parsed = importer.parse_feed(f.read_bytes())
        with db.connect() as conn:
            conn.execute("INSERT INTO shops(shop_id,name,feed_url,payment_mode,status,created_at,pickup_json) VALUES (?,?,?,?,?,?,?)",
                         (f.stem, parsed["name"], "https://x/" + f.name, "simulator", "active", 0, '{"address": "demo"}'))
        importer.import_offers(f.stem, parsed["offers"], parsed["stats"])
    engine._warm.update(at=0.0, links=None, pop={}, cat={}, types={}, busy=False)
    yield Shop()
    engine._warm.update(at=0.0, links=None, pop={}, cat={}, types={}, busy=False)
    get_settings.cache_clear()


class Shop:
    def find(self, name: str) -> dict[str, Any]:
        from app import db
        with db.connect() as conn:
            return dict(conn.execute("SELECT * FROM offers WHERE name LIKE ? ORDER BY available DESC, shop_id LIMIT 1", (f"%{name}%",)).fetchone())

    def sql(self, q: str, *a: Any) -> None:
        from app import db
        with db.connect() as conn:
            conn.execute(q, a)

    def event(self, name: str, event: str = "offer_viewed", buyer: str = "web:t", price: float | None = None) -> dict[str, Any]:
        from app.analytics import events as ev
        o = self.find(name)
        ev.track(event, buyer_id=buyer, shop_id=o["shop_id"], offer_id=o["offer_id"], price=price or float(o["price"]))
        return o

    def search(self, query: str, max_price: float | None = None) -> None:
        from app.analytics import events as ev
        ev.track("search_performed", buyer_id="web:t", query=query, max_price=max_price)

    def order(self, name: str, status: str = "paid", days: float = 5, buyer: str = "web:t") -> dict[str, Any]:
        from app.db import dumps
        o = self.find(name)
        self.sql("INSERT INTO orders(order_id,shop_id,buyer_id,status,items_json,total,currency,cart_hash,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                 f"PR-{name}{status}{buyer}", o["shop_id"], buyer, status,
                 dumps([{"offer_id": o["offer_id"], "name": o["name"], "quantity": 1, "price": o["price"]}]), o["price"], "RUB", "x",
                 time.time() - days * 86400, time.time())
        return o

    def recs(self, buyer: str | None = "web:t", **kw: Any) -> dict[str, Any]:
        from app.recs import engine
        return engine.recommend(buyer, **kw)


def names(r: dict[str, Any], shelf: str = "for_you") -> str:
    return " | ".join(o["name"] for o in r[shelf])


def test_viewed_product_returns_and_related_ones_are_offered(shop):
    shop.event("Вихрь П-800")
    r = shop.recs()
    assert "Вихрь П-800" in names(r, "again") and "Вихрь П-800" not in names(r)
    assert "Перфоратор" in r["for_you"][0]["name"] and "SDS-plus" in names(r)
    assert all(o["reason"]["name"].startswith("Перфоратор") for o in r["for_you"])
    assert not r["learned"]


def test_every_card_is_a_current_catalog_offer(shop):
    shop.event("GeForce RTX 4070")
    shop.search("беспроводные наушники", 10000)
    from app.catalog.search import get_offer
    r = shop.recs(limit=12)
    assert len(r["for_you"]) >= 5
    for o in r["for_you"] + r["again"]:
        row = get_offer(o["shop_id"], o["offer_id"])
        assert row and row["price"] == o["price"] and row["name"] == o["name"] and row["available"] != 0


def test_bought_durable_is_not_offered_again(shop):
    shop.order("Вихрь П-800")
    r = shop.recs()
    assert "Перфоратор" not in names(r) + names(r, "again") and "бур" in names(r).lower()


def test_a_bought_type_returns_when_the_buyer_chooses_it_again(shop):
    shop.order("Вихрь П-800")
    assert "Перфоратор" not in names(shop.recs())
    o = shop.find("Перфоратор Вихрь П-800")
    from app.recs.catalog import load
    other = next(p for p in load(None).by_kind["rotary_hammer"] if p.best["available"] == 1 and "П-800" not in p.best["name"])
    from app.analytics import events as ev
    ev.track("offer_viewed", buyer_id="web:t", shop_id=other.best["shop_id"], offer_id=other.best["offer_id"], price=other.price)
    r = shop.recs()
    assert "Перфоратор" in names(r) and other.best["name"] in names(r, "again")
    assert o["name"] not in names(r, "again")                 # bought and not opened since


def test_returned_and_hidden_products_disappear(shop):
    shop.event("Вихрь П-800")
    first = shop.recs()["for_you"][0]
    shop.event("Вихрь П-800", "rec_hidden")
    from app.analytics import events as ev
    ev.track("rec_hidden", buyer_id="web:t", shop_id=first["shop_id"], offer_id=first["offer_id"])
    r = shop.recs()
    assert not r["again"] and first["name"] not in names(r)
    shop.order("Звукон Air 3", "refunded")
    shop.search("наушники")
    assert "Звукон Air 3" not in names(shop.recs(limit=12))


def test_sold_out_and_price_change_are_seen_at_once(shop):
    o = shop.event("Кипяток 1.7", price=float(shop.find("Кипяток 1.7")["price"]) + 500)
    assert shop.recs()["again"][0]["cheaper_by"] == 500
    shop.sql("UPDATE offers SET available=0 WHERE shop_id=? AND offer_id=?", o["shop_id"], o["offer_id"])
    assert "Кипяток 1.7" not in names(shop.recs(), "again")


def test_price_limit_from_the_search_is_respected(shop):
    shop.search("кроссовки для бега", 9000)
    r = shop.recs()
    shoes = [o for o in r["for_you"] if "Кроссовки" in o["name"]]
    assert shoes and all(float(o["price"]) <= 9000 for o in shoes)


def test_pc_parts_fit_the_bought_ones_and_each_other(shop):
    from app.catalog import pc
    cpu = shop.order("Ryzen 5 7600")
    r = shop.recs(limit=12)
    build = {pc.kind_of(o): pc._offer(shop.find(o["name"])) for o in reversed(r["for_you"]) if pc.kind_of(o)}
    assert {"mb", "ram", "psu", "case"} <= build.keys() and "cpu" not in build
    assert "cool" not in build                      # this processor comes with a cooler
    assert not [c for c in pc.check({**build, "cpu": pc._offer(cpu)}) if c["status"] == "fail"]


def test_cart_is_not_recommended_back(shop):
    o = shop.find("Звукон Air 3")
    r = shop.recs("web:other", cart=[(o["shop_id"], o["offer_id"])])
    # the product itself never comes back; other models of the type may: people go on comparing (bench/recs/site_check.py)
    assert o["name"] not in names(r) + names(r, "again") + names(r, "deals")


def test_extension_list_is_used_but_not_stored(shop):
    from app import db
    with db.connect() as conn:
        before = "\n".join(conn.iterdump())
    r = shop.recs(None, ext=[{"name": "Видеокарта Palit GeForce RTX 4060 Ti Dual 8GB", "price": 43990, "ts": time.time()}])
    assert "Видеокарта" in r["for_you"][0]["name"] and r["for_you"][0]["reason"]["code"] == "similar_ext"
    with db.connect() as conn:
        assert "\n".join(conn.iterdump()) == before


def test_the_same_model_goes_first(shop):
    for n in ("4060 Ti", "4070 SUPER", "4060"):
        r = shop.recs(None, ext=[{"name": f"Видеокарта Palit GeForce RTX {n} Dual", "price": 50000, "ts": time.time()}])
        assert f"RTX {n} " in r["for_you"][0]["name"]


def test_unrelated_history_gives_nothing_and_a_newcomer_gets_discounts(shop):
    r = shop.recs(None, ext=[{"name": "Корм для кошек 2 кг", "price": 900, "ts": 1}])
    assert not r["for_you"] and not r["again"]
    r = shop.recs("web:new")
    assert r["history"] == 0 and r["deals"] and all(float(o["oldprice"]) > float(o["price"]) for o in r["deals"])


def test_buyers_do_not_see_each_other(shop):
    shop.event("Вихрь П-800", buyer="web:someone")
    assert shop.recs("web:t")["history"] == 0


def test_widget_shows_only_its_shop(shop):
    shop.event("Вихрь П-800")                                   # seen in another shop: not this shop's business
    assert not shop.recs(shop_id="stroydvor")["for_you"]
    shop.event("GBH 2-26")
    r = shop.recs(shop_id="stroydvor", limit=12)
    assert {o["shop_id"] for o in r["for_you"] + r["again"]} <= {"stroydvor"} and r["for_you"]


def test_links_are_learned_from_people_not_from_tests(shop, monkeypatch):
    from app.recs import engine
    monkeypatch.setattr(engine, "MIN_BUYERS", 20)
    for n in range(25):
        shop.event("Кипяток 1.7", buyer=f"bench:{n}")
        shop.event("Коврик для йоги", buyer=f"bench:{n}")
    shop.event("Кипяток 1.7")
    r = shop.recs()
    assert not r["learned"] and "Коврик" not in names(r)
    for n in range(25):
        shop.event("Кипяток 1.7", buyer=f"web:{n}")
        shop.event("Коврик для йоги", buyer=f"web:{n}")
    engine._warm["at"] = 0.0
    r = shop.recs()
    assert r["learned"] and any("Коврик" in o["name"] and o["reason"]["code"] == "together" for o in r["for_you"])


def test_tree_evaluator():
    from app.recs.features import NAMES, Trees
    t = Trees({"features": NAMES, "trees": [[[0], [1.0], [-1], [-2], [0], [10.0, 20.0]], [[1], [0.5], [-1], [-2], [1], [1.0, 2.0]]]})
    nan = float("nan")
    assert t.score([1.0, 0.0]) == 11 and t.score([2.0, 1.0]) == 22 and t.score([nan, nan]) == 21
    with pytest.raises(ValueError):
        Trees({"features": ["other"], "trees": []})


def test_model_file_matches_the_code():
    from app.recs import engine
    from app.recs.taxonomy import KINDS
    trees, trans, prior = engine.model()
    assert len(trees.trees) > 100 and set(trans) <= set(KINDS) and set(prior) <= set(KINDS)
    raw = json.loads((Path(engine.__file__).parent / "model.json").read_text(encoding="utf-8"))
    assert raw["trans"]["cpu"]["mb"] > 1 and "hose" not in raw["trans"]      # learned; types with too few people are left out


def test_api_contract():
    from pydantic import ValidationError

    from app.api.recs import ExtRecsIn, RecsIn
    with pytest.raises(ValidationError):   # the site where a product was seen is not accepted
        ExtRecsIn(items=[{"name": "Наушники", "price": 1, "domain": "shop.example"}])
    with pytest.raises(ValidationError):
        RecsIn(limit=100)


def test_extension_archive_is_built_from_the_sources():
    """The archive people download is committed: after a change in extension/ run `make extension`."""
    import zipfile
    root = FEEDS.parent
    src = {p.relative_to(root / "extension").as_posix(): p.read_bytes() for p in (root / "extension").rglob("*") if p.is_file()}
    with zipfile.ZipFile(root / "app/ui/static/prilavok-extension.zip") as z:
        packed = {n.split("/", 1)[1]: z.read(n) for n in z.namelist()}

    def text(d):      # line endings differ between a Windows checkout and the server
        return {k: v if k.endswith(".png") else v.replace(b"\r\n", b"\n") for k, v in d.items()}
    assert text(packed) == text(src)


def test_the_choice_stays_wide_for_the_type_being_chosen(shop):
    shop.event("RTX 4060")
    r = shop.recs()["for_you"]
    from app.recs.taxonomy import kind_of
    gpus = sum(kind_of(c["name"]) == "gpu" for c in r)
    assert gpus > 3 and gpus < len(r) <= 10


def test_rules_page_has_the_required_text_and_the_owner(monkeypatch):
    from fastapi.testclient import TestClient

    from app.config import get_settings
    from app.main import app
    static = Path(__file__).resolve().parents[1] / "app/ui/static"
    notice = "На информационном ресурсе применяются рекомендательные технологии"
    assert notice in (static / "common.js").read_text(encoding="utf-8")
    assert all("data-eco" in p.read_text(encoding="utf-8") for p in static.glob("*.html"))
    assert (static / "buyer.js").read_text(encoding="utf-8").count("${REC_NOTICE}") == 2      # the widget and the chat have no footer
    monkeypatch.setenv("PRILAVOK_OWNER_NAME", "Иванов И. И. <b>")
    monkeypatch.setenv("PRILAVOK_OWNER_EMAIL", "law@example.com")
    get_settings.cache_clear()
    try:
        page = TestClient(app).get("/recommendations")
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
    assert page.status_code == 200 and "осуществляется сбор, систематизация и анализ сведений" in page.text
    assert "Иванов И. И. &lt;b&gt;" in page.text and "mailto:law@example.com" in page.text


def test_a_type_in_the_cart_is_still_compared(shop):
    a = shop.event("RTX 4060")
    r = shop.recs(cart=[(a["shop_id"], a["offer_id"])])
    assert "RTX 4060" in names(r) and all(o["offer_id"] != a["offer_id"] for o in r["for_you"] + r["again"])


def test_goods_outside_the_dictionary_use_the_category_of_the_shop(shop):
    o = shop.find("RTX 4060")
    from app import db
    with db.connect() as conn:
        for n, (name, cat) in enumerate([("Смартфон Альфа", "Смартфоны"), ("Смартфон Бета", "Смартфоны"), ("Чехол для наушников", "Чехлы")]):
            conn.execute("INSERT INTO offers(shop_id,offer_id,name,price,currency,available,category,updated_at) VALUES (?,?,?,?,'RUB',1,?,1)",
                         (o["shop_id"], f"new{n}", name, str(9000 + n), cat))
    shop.event("Смартфон Альфа")
    r = shop.recs()
    assert "Смартфон Бета" in names(r) and "Чехол" not in names(r)
    from app.recs.taxonomy import kind_of
    assert kind_of("Чехол для наушников") is None and kind_of("Наушники для спорта") == "hp_sport" and kind_of("Кулер для процессора") == "cool"


def test_big_catalog_is_ranked_quickly_and_sees_a_new_price(shop):
    from app import db
    o = shop.find("RTX 4060")
    with db.connect() as conn:
        conn.executemany("INSERT INTO offers(shop_id,offer_id,name,price,currency,available,category,updated_at) VALUES (?,?,?,?,'RUB',1,?,1)",
                         [(o["shop_id"], f"b{n}", f"Лампа {n}", str(100 + n % 997), f"Лампы {n % 20}") for n in range(8000)])
    shop.event("Лампа 21")
    first = shop.recs()
    t = time.perf_counter()
    again = shop.recs()
    assert time.perf_counter() - t < 1 and [c["offer_id"] for c in first["for_you"]] == [c["offer_id"] for c in again["for_you"]]
    assert len(again["for_you"]) >= 8 and all(c["name"].startswith("Лампа") for c in again["for_you"])
    hit = again["for_you"][0]
    shop.sql("UPDATE offers SET available=0 WHERE offer_id=?", hit["offer_id"])
    assert hit["offer_id"] not in [c["offer_id"] for c in shop.recs()["for_you"]]
