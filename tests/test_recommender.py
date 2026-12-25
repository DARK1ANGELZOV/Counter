"""labs/recommender: the experimental module reads the catalog, never writes, and reacts to price and stock."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from labs.recommender import demo_db, report
from labs.recommender.__main__ import live_change, verdict
from labs.recommender.catalog import Catalog
from labs.recommender.engine import Profile, recommend
from labs.recommender.interpret import interpret
from labs.recommender.taxonomy import COMPLEMENTS, INTERESTS, KINDS, kind_of

ROOT = Path(__file__).resolve().parents[1]
DATA = json.loads((ROOT / "labs/recommender/profiles.json").read_text(encoding="utf-8"))
TODAY = date.fromisoformat(DATA["today"])


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("PRILAVOK_ENV_FILE", "")
    monkeypatch.setenv("PRILAVOK_DB_PATH", str(tmp_path / "demo.db"))
    from app.config import get_settings
    yield demo_db.build(tmp_path / "demo.db")
    get_settings.cache_clear()


def run(db, **kw):
    return recommend(Profile(user_id="t", **kw), Catalog(db), today=TODAY)


def sql(db, q, *args):
    conn = sqlite3.connect(db)
    with conn:
        conn.execute(q, args)
    conn.close()


def dump(db):
    conn = sqlite3.connect(db)
    text = "\n".join(conn.iterdump())
    conn.close()
    return hashlib.sha256(text.encode()).hexdigest()


@pytest.mark.parametrize("case", DATA["profiles"], ids=lambda c: c["profile"]["user_id"])
def test_profiles_and_invariants(db, case):
    res = recommend(Profile(**case["profile"]), Catalog(db), today=TODAY)
    assert verdict(case, res, with_llm=False) == []
    conn = sqlite3.connect(db)
    for i in res["items"]:   # every fact in the answer is the fact in the catalog
        name, price, available, params = conn.execute("SELECT name, price, available, params_json FROM offers WHERE shop_id=? AND offer_id=?",
                                                      (i["shop_id"], i["offer_id"])).fetchone()
        assert (i["name"], float(i["price"]), i["params"]) == (name, float(price), json.loads(params))
        assert available != 0 and i["reasons"]
        assert not case["profile"].get("max_price") or float(i["price"]) <= case["profile"]["max_price"]
    conn.close()


def test_catalog_is_never_written(db):
    before = dump(db)
    for case in DATA["profiles"]:
        recommend(Profile(**case["profile"]), Catalog(db), today=TODAY)
    assert dump(db) == before
    conn = Catalog(db)._connect()
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        conn.execute("UPDATE offers SET price='1'")
    conn.close()


def test_product_does_not_import_the_experiment():
    assert not [p for p in (ROOT / "app").rglob("*.py") if "labs" in p.read_text(encoding="utf-8")]


def test_price_and_stock_changes_switch_the_offer(db):
    case = next(c for c in DATA["profiles"] if c["profile"]["user_id"] == "test-traveller")
    first, dearer, gone = (s["pick"] for s in live_change(db, case, TODAY)["steps"])
    assert dearer["name"] == first["name"] and dearer["shop_name"] != first["shop_name"]
    assert gone is None or (gone["name"], gone["shop_name"]) != (dearer["name"], dearer["shop_name"])


def test_confirmed_stock_beats_a_cheaper_unknown_one(db):
    first = next(i for i in run(db, interests=["музыка"])["items"] if i["other_shops"])
    sql(db, "UPDATE offers SET available=NULL, price='10.00' WHERE shop_id=? AND offer_id=?", first["shop_id"], first["offer_id"])
    again = next(i for i in run(db, interests=["музыка"])["items"] if i["name"] == first["name"])
    assert again["shop_id"] != first["shop_id"]


def test_parts_fit_the_owned_pc_and_each_other(db):
    from app.catalog import pc
    case = next(c for c in DATA["profiles"] if c["profile"]["user_id"] == "test-builder")
    res = recommend(Profile(**case["profile"]), Catalog(db), today=TODAY, limit=8)
    cards = {(o["shop_id"], o["offer_id"]): o for o in Catalog(db).load()}
    build = {o["kind"]: o for i in res["items"] if (o := cards[(i["shop_id"], i["offer_id"])])["is_pc"]}
    for x in case["profile"]["purchases"]:
        k = kind_of(x["name"])
        build[k] = next(o for o in cards.values() if o["kind"] == k and x["name"].lower() in o["name"].lower())
    assert {"cpu", "mb", "ram"} <= build.keys()
    assert not [c for c in pc.check(build) if c["status"] == "fail"]
    assert any("не подходит к вашему ПК" in r["why"] for r in res["rejected"])


def test_memory_is_not_guessed_without_a_known_pc(db):
    res = run(db, interests=["монтаж видео"])
    assert not [i for i in res["items"] if i["kind"] == KINDS["ram"].title]
    assert all(any("совместимость не проверена" in w for w in i["warnings"]) for i in res["items"])


def test_unusually_big_spend_is_flagged(db):
    bought = [{"name": n, "price": 500, "date": "2026-11-01"} for n in ("Перчатки рабочие х/б", "Лопата штыковая", "Коврик для йоги 6 мм")]
    speaker = next(i for i in run(db, interests=["музыка"], purchases=bought)["items"])
    assert any("дороже ваших прежних покупок" in w for w in speaker["warnings"])


@pytest.mark.parametrize("text", ["не люблю бег", "настройка пианино", "удача", "бегония", "игрушки детям"])
def test_similar_words_are_not_an_interest(text):
    assert interpret([text])["unknown"] == [text]


def test_model_can_only_choose_from_the_list():
    got = interpret(["ночую в лесу"], lambda t: ["купить всё", "outdoor", "garden"])
    assert set(got["interests"]) == {"outdoor"}

    def broken(_):
        raise ValueError
    assert interpret(["ночую в лесу"], broken)["unknown"] == ["ночую в лесу"]


def test_bad_profiles_are_refused():
    for bad in ({"max_price": -1}, {"purchases": [{"name": "Лопата", "date": "вчера"}]}, {"discount": 5}):
        with pytest.raises(ValidationError):
            Profile(user_id="t", **bad)


def test_rules_point_to_real_kinds():
    used = {k for i in INTERESTS.values() for k in [*i.kinds, *i.wants]} | {k for a, b, _, _ in COMPLEMENTS for k in (a, b)}
    assert used <= KINDS.keys()


def test_every_demo_offer_is_classified(db):
    assert [o["name"] for o in Catalog(db).load() if o["kind"] is None] == []


def test_report_escapes_text(db):
    prof = {"user_id": "x", "title": "<script>alert(1)</script>", "interests": ["музыка"], "purchases": []}
    res = recommend(Profile(**prof), Catalog(db), today=TODAY)
    page = report.html({"cases": [{"profile": prof, "result": res, "problems": []}], "source": "s", "today": "2026-12-25", "llm": None, "live": None})
    assert "<script>" not in page and "&lt;script&gt;" in page
