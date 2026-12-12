"""PC builder: every compatibility rule, the budget search and the named-parts check, on the demo PC feeds."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

FEEDS = Path(__file__).resolve().parents[1] / "demo_feeds"


@pytest.fixture()
def pc_env(env: dict[str, Any]) -> dict[str, Any]:
    from app import db
    from app.catalog import importer
    for sid, fn in (("komp", "kompmaster.yml"), ("sklad", "cifrosklad.yml")):
        parsed = importer.parse_feed((FEEDS / fn).read_bytes())
        with db.connect() as conn:
            conn.execute("INSERT INTO shops(shop_id,name,feed_url,payment_mode,status,created_at,pickup_json) VALUES (?,?,?,?,?,?,?)",
                         (sid, parsed["name"], "https://x/" + fn, "simulator", "active", 0, '{"address": "test"}'))
        importer.import_offers(sid, parsed["offers"], parsed["stats"])
    from app.agents import need
    need._cache.update(at=0.0, types=[])   # product types are cached per process; this catalog is new
    return env


def _o(shop: str, oid: str) -> dict[str, Any]:
    from app.catalog import pc
    return next(o for o in pc.parts(shop)[shop][next(k for k, v in pc.parts(shop)[shop].items() if any(x["offer_id"] == oid for x in v))]
                if o["offer_id"] == oid)


def _status(checks: list[dict[str, str]], title: str) -> str:
    return next(c["status"] for c in checks if c["check"] == title)


def test_kinds_come_from_shop_categories(pc_env: dict[str, Any]) -> None:
    from app.catalog import pc
    kinds = pc.parts("komp")["komp"]
    assert set(kinds) == set(pc.KINDS)
    assert all(o["offer_id"].startswith("cool") for o in kinds["cool"])   # «Кулер для процессора» is not a processor
    assert len(kinds["cpu"]) == 8


def test_socket_memory_case_power_rules(pc_env: dict[str, Any]) -> None:
    from app.catalog import pc
    c = pc.check({"cpu": _o("komp", "cpu-7600"), "mb": _o("komp", "mb-b550")})
    assert _status(c, "Сокет процессора и платы") == "fail" and "AM5" in c[0]["detail"] and "AM4" in c[0]["detail"]
    c = pc.check({"mb": _o("komp", "mb-b650m"), "ram": _o("komp", "ram-d4-16")})
    assert _status(c, "Тип памяти и плата") == "fail"
    c = pc.check({"mb": _o("komp", "mb-b650"), "case": _o("komp", "case-m")})
    assert _status(c, "Плата помещается в корпус") == "fail"           # ATX board, mATX case
    c = pc.check({"gpu": _o("komp", "gpu-4070tis"), "case": _o("komp", "case-m")})
    assert _status(c, "Видеокарта помещается в корпус") == "fail"       # 336 mm > 300 mm
    c = pc.check({"cpu": _o("komp", "cpu-14700k"), "gpu": _o("komp", "gpu-4070tis"), "psu": _o("komp", "psu-650")})
    psu = next(x for x in c if x["check"] == "Мощность блока питания")
    # 253 + 285 + 60 = 598 W, ×1.3 = 777.4 W > 650 W
    assert psu["status"] == "fail" and "598 Вт" in psu["detail"] and "777.4 Вт" in psu["detail"]
    c = pc.check({"cpu": _o("komp", "cpu-13400f"), "gpu": None, "cool": None})
    assert _status(c, "Охлаждение процессора") == "fail" and _status(c, "Вывод изображения") == "fail"   # OEM, no iGPU
    c = pc.check({"cpu": _o("komp", "cpu-7600"), "gpu": None, "cool": None})
    assert _status(c, "Охлаждение процессора") == "ok" and _status(c, "Вывод изображения") == "ok"


def test_gaming_build_in_budget_is_compatible_and_strongest(pc_env: dict[str, Any]) -> None:
    from app.catalog import pc
    r = pc.build(120000, "games")
    assert r["ok_build"]
    best = r["best"]
    assert best["all_ok"] and Decimal(best["total"]) <= 120000
    assert sum(Decimal(p["price"]) for p in best["parts"]) == Decimal(best["total"])
    kinds = {p["kind"] for p in best["parts"]}
    assert {"cpu", "mb", "ram", "gpu", "psu", "case", "ssd"} <= kinds
    assert len({p["shop_id"] for p in best["parts"]}) == 1               # one shop → one order
    # no other compatible build in the budget has a stronger graphics class
    assert best["classes"]["gpu"] >= 6
    if "cheaper" in r:
        assert Decimal(r["cheaper"]["total"]) < Decimal(best["total"])


def test_budget_too_small_reports_cheapest(pc_env: dict[str, Any]) -> None:
    from app.catalog import pc
    r = pc.build(20000, "games")
    assert not r["ok_build"] and Decimal(r["over_budget_by"]) > 0 and r["cheapest"]["all_ok"]


def test_office_build_needs_no_graphics_card(pc_env: dict[str, Any]) -> None:
    from app.catalog import pc
    r = pc.build(60000, "office")
    assert r["ok_build"] and not any(p["kind"] == "gpu" for p in r["best"]["parts"])
    assert any(c["check"] == "Вывод изображения" and c["status"] == "ok" for c in r["best"]["checks"])


def test_named_parts_check_does_not_confuse_ryzen_with_radeon(pc_env: dict[str, Any]) -> None:
    from app.catalog import pc
    items = pc.find_named("Подойдёт ли Ryzen 5 7600 к плате B550?")
    names = {i["offer_id"] for i in items}
    assert "cpu-7600" in names and "gpu-7600" not in names and "mb-b550" in names
    r = pc.check_items(items)
    assert not r["all_ok"] and any(c["check"] == "Сокет процессора и платы" and c["status"] == "fail" for c in r["checks"])


def test_tools_run_for_agent(pc_env: dict[str, Any]) -> None:
    from app.mcp import tools
    r = tools.run("pc_build", {"budget": 90000, "purpose": "games"}, "web:t", "agent")
    assert r["ok"] and r["result"]["ok_build"]
    r = tools.run("pc_check", {"text": "Core i5-12400F и Схема B760M-D4"}, "web:t", "agent")
    assert r["ok"] and r["result"]["found"] and all(c["status"] != "fail" for c in r["result"]["checks"])
    assert "Видеокарта" in r["result"]["missing"]          # 12400F has no integrated graphics
    r = tools.run("pick_by_specs", {"query": "видеокарта", "criterion": "видеопамять"}, "web:t", "agent")
    assert r["ok"] and r["result"]["best"]["value"].startswith("16")
    r = tools.run("buying_guide", {"topic": "как выбрать видеокарту"}, "web:t", "agent")
    assert r["ok"] and r["result"]["found"] and r["result"]["topic"] == "видеокарта"


def _no_model(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    from app.agents import buyer_agent as ba
    monkeypatch.setattr(ba, "provider", lambda: "local")
    called: list[str] = []

    def fake_loop(messages: list[Any], buyer: str, events: list[dict[str, Any]], system: str = "") -> None:
        called.append("model")
        events.append({"type": "assistant", "text": "ответ модели", "ts": 0})
    monkeypatch.setattr(ba, "_loop_local", fake_loop)
    return called


@pytest.mark.parametrize("text,tool,policy", [
    ("Собери игровой компьютер до 120 000 ₽", "pc_build", "pc_by_code"),
    ("Подойдёт ли Ryzen 5 7600 к плате B550?", "pc_check", "compat_by_code"),
    ("Какая самая большая видеопамять у видеокарты до 60000", "pick_by_specs", "rank_by_code"),
    ("Как выбрать видеокарту?", "buying_guide", "guide_by_code"),
])
def test_routes_answer_by_code(pc_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch, text: str, tool: str, policy: str) -> None:
    from app.agents import buyer_agent as ba
    called = _no_model(monkeypatch)
    sid = ba.new_session("bench:t")["session_id"]
    evs = ba.chat(sid, text)
    assert tool in [e["name"] for e in evs if e["type"] == "tool"]
    final = [e for e in evs if e["type"] == "assistant"][-1]
    assert final["policy"] == policy and not called and "⚠" not in final["text"]


def test_build_reply_numbers_come_from_the_tool(pc_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    from app.agents import buyer_agent as ba
    _no_model(monkeypatch)
    sid = ba.new_session("bench:t")["session_id"]
    evs = ba.chat(sid, "собери пк для монтажа видео до 150к с wi-fi")
    tool = next(e for e in evs if e["type"] == "tool" and e["name"] == "pc_build")
    assert tool["args"] == {"budget": 150000.0, "purpose": "work", "wifi": True}
    final = [e for e in evs if e["type"] == "assistant"][-1]
    best = tool["result"]["best"]
    assert f"{float(best['total']):,.0f}".replace(",", "\u00a0") in final["text"]
    assert all(p["kind"] != "mb" or "Wi-Fi" in p["specs"] and p["specs"]["Wi-Fi"] == "есть" for p in best["parts"])


def test_english_build_reply(pc_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    from app.agents import buyer_agent as ba
    _no_model(monkeypatch)
    sid = ba.new_session("bench:t")["session_id"]
    evs = ba.chat(sid, "build me a gaming PC under 100k", lang="en")
    final = [e for e in evs if e["type"] == "assistant"][-1]
    assert final["policy"] == "pc_by_code" and final["text"].startswith("Best build")
