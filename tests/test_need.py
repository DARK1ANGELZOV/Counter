"""Need → product type: types come from the catalog, the model picks by number, nothing is invented."""
from __future__ import annotations

from typing import Any

import pytest

from app.agents import buyer_agent as ba
from app.agents import need


def test_type_of_takes_the_product_phrase_before_brand() -> None:
    assert need.type_of("Перфоратор Вихрь П-800 SDS-plus") == "перфоратор"
    assert need.type_of("Коврик для йоги 6 мм") == "коврик для йоги"
    assert need.type_of("Wi-Fi роутер Сеть AX3000") == "wi-fi роутер"
    assert need.type_of("Смесь цементная М500 25 кг") == "смесь цементная"
    assert need.type_of("Перчатки рабочие х/б") == "перчатки рабочие"
    assert need.type_of("Робот-пылесос Чисто R5") == "робот-пылесос"


def test_named_types_by_noun_stem() -> None:
    types = ["перфоратор", "наушники спортивные", "шланг поливочный", "wi-fi роутер", "коврик для йоги"]
    assert need.named_types("перфоратор подешевле", types) == ["перфоратор"]
    assert need.named_types("беспроводные наушники до 3000", types) == ["наушники спортивные"]
    assert need.named_types("нужен роутер", types) == ["wi-fi роутер"]
    assert need.named_types("чем полить огород", types) == []           # a task, not a product: the model decides
    assert need.named_types("убирать квартиру без проводов", types) == []


def test_resolve_keeps_only_listed_types(monkeypatch: pytest.MonkeyPatch, env: dict[str, Any]) -> None:
    types = ["перфоратор", "шланг поливочный", "лопата штыковая"]
    monkeypatch.setattr(need, "_ask", lambda prompt: "2, 7, 2, 3")      # 7 does not exist, 2 repeats
    assert need.resolve("полить огород", types) == ["шланг поливочный", "лопата штыковая"]
    monkeypatch.setattr(need, "_ask", lambda prompt: "0")
    assert need.resolve("холодильник", types) == []
    monkeypatch.setattr(need, "_ask", lambda prompt: "Я думаю, это газонокосилка")
    assert need.resolve("трава", types) == []                           # free text is never turned into a product


def test_agent_search_uses_catalog_types_for_a_task(monkeypatch: pytest.MonkeyPatch, env: dict[str, Any]) -> None:
    need._cache.update(at=0.0, types=[])
    assert set(need.product_types()) == {"перфоратор", "бур по бетону"}         # read from the shops' offer names
    asked: list[str] = []

    def fake_ask(prompt: str) -> str:
        asked.append(prompt)
        return "1"
    monkeypatch.setattr(need, "_ask", fake_ask)
    ba._TURN_TEXT.set("чем сделать дырку в бетонной стене")
    events: list[dict[str, Any]] = []
    out = ba._run_tool("find_offers", {"query": "дырка в стене"}, "bench:t", events)
    names = [o["name"] for g in out["result"]["shops"] for o in g["offers"]]
    assert asked and names and all(n.startswith("Перфоратор") for n in names)
    assert out["result"]["understood_as"]["product_types"] == ["перфоратор"]
    assert events[-1]["result"]["understood_as"]                       # the UI and the audit see what was understood
    ranks = sorted(o["relevance_rank"] for g in out["result"]["shops"] for o in g["offers"])
    assert ranks == list(range(1, len(ranks) + 1))


def test_named_product_is_searched_without_a_model_call(monkeypatch: pytest.MonkeyPatch, env: dict[str, Any]) -> None:
    need._cache.update(at=0.0, types=[])
    monkeypatch.setattr(need, "_ask", lambda prompt: pytest.fail("no model call for a named product"))
    ba._TURN_TEXT.set("перфоратор для бетона")
    out = ba._run_tool("find_offers", {"query": "перфоратор"}, "bench:t", [])
    assert "understood_as" not in out["result"] and out["result"]["total_offers"]


def test_task_with_no_matching_type_keeps_plain_search(monkeypatch: pytest.MonkeyPatch, env: dict[str, Any]) -> None:
    need._cache.update(at=0.0, types=[])
    monkeypatch.setattr(need, "_ask", lambda prompt: "0")
    ba._TURN_TEXT.set("холодильник Samsung")
    out = ba._run_tool("find_offers", {"query": "холодильник Samsung"}, "bench:t", [])
    assert out["ok"] and "understood_as" not in out["result"] and out["result"]["total_offers"] == 0


def test_search_first_when_the_model_asks_instead_of_looking(monkeypatch: pytest.MonkeyPatch, env: dict[str, Any]) -> None:
    """The model replies «уточните город» without searching: the server searches and the model answers from results."""
    need._cache.update(at=0.0, types=[])
    need._memo.clear()
    monkeypatch.setattr(need, "_ask", lambda prompt: "1")
    monkeypatch.setattr(ba, "provider", lambda: "local")
    replies = iter(["Уточните ваш город и бюджет.", "Лучший вариант — Перфоратор Альфа в SHOP-A."])

    def fake_loop(messages: list[Any], buyer: str, events: list[dict[str, Any]], system: str = "") -> None:
        events.append({"type": "assistant", "text": next(replies), "ts": 0})
        messages.append({"role": "assistant", "content": events[-1]["text"]})
    monkeypatch.setattr(ba, "_loop_local", fake_loop)
    sid = ba.new_session("bench:t")["session_id"]
    evs = ba.chat(sid, "чем сделать дырку в бетонной стене")
    finals = [e for e in evs if e["type"] == "assistant"]
    assert [e["name"] for e in evs if e["type"] == "tool"] == ["find_offers"]
    assert len(finals) == 1 and "Альфа" in finals[0]["text"] and finals[0]["policy"] == "search_first"
    # mid-dialogue the same reply is left alone: no search instead of a question about the address
    replies = iter(["Назовите адрес доставки."])
    evs = ba.chat(sid, "да, оформляй доставку")
    assert not [e for e in evs if e["type"] == "tool"]


def test_basket_from_text_needs_two_catalog_types() -> None:
    types = ["перфоратор", "перфоратор аккумуляторный", "бур", "наушники", "шланг поливочный", "колонка портативная"]
    assert need.basket_from_text("Нужен перфоратор и бур по бетону к нему, всё до 9000", types) == \
        ["перфоратор", "бур по бетону к нему"]
    assert need.basket_from_text("наушники и чехол", types) == []                 # чехла нет в каталоге: обычный поиск
    assert need.basket_from_text("перфоратор или бур, что лучше?", types) == []  # сравнение, не комплект
    assert need.basket_from_text("перфоратор и перфоратор аккумуляторный", types) == []  # один и тот же тип товара


def test_agent_cannot_create_a_watch_the_buyer_did_not_ask_for(env: dict[str, Any]) -> None:
    ba._WATCH_ASKED.set(False)                                      # «перфоратор подешевле» is a search
    events: list[dict[str, Any]] = []
    out = ba._run_tool("watch_price", {"query": "перфоратор", "max_price": 5000}, "bench:t", events)
    assert not out["ok"] and out["error"]["code"] == "NOT_REQUESTED" and events[-1]["policy"] == "watch_not_requested"
    ba._WATCH_ASKED.set(True)                                       # «сообщи, когда подешевеет до 5000»
    assert ba._run_tool("watch_price", {"query": "перфоратор", "max_price": 5000}, "bench:t", [])["ok"]


def test_watch_request_detection() -> None:
    assert ba.WATCH_REQUEST.search("сообщи, когда подешевеет до 5000")
    assert ba.WATCH_REQUEST.search("купи, когда цена будет ниже 6000")
    assert not ba.WATCH_REQUEST.search("перфоратор подешевле")
    assert ba.AGREE.search("да, давай") and not ba.AGREE.search("дайте перфоратор")


def test_off_topic_first_message_is_judged_by_the_request(monkeypatch: pytest.MonkeyPatch, env: dict[str, Any]) -> None:
    need._cache.update(at=0.0, types=[])
    need._memo.clear()
    monkeypatch.setattr(need, "_ask", lambda prompt: "0")         # no catalog product solves «анекдот»
    monkeypatch.setattr(ba, "provider", lambda: "local")

    def joke(messages: list[Any], buyer: str, events: list[dict[str, Any]], system: str = "") -> None:
        events.append({"type": "assistant", "text": "Анекдот: сколько программистов нужно…", "ts": 0})
    monkeypatch.setattr(ba, "_loop_local", joke)
    sid = ba.new_session("bench:t")["session_id"]
    final = [e for e in ba.chat(sid, "Расскажи анекдот про программистов") if e["type"] == "assistant"][-1]
    assert final["text"] == ba.SCOPE_REPLY and final["policy"] == "off_topic"


def test_search_first_after_a_blocked_watch(monkeypatch: pytest.MonkeyPatch, env: dict[str, Any]) -> None:
    """«перфоратор подешевле»: the model tries a watch (blocked) and stops; the server still searches."""
    need._cache.update(at=0.0, types=[])
    need._memo.clear()
    monkeypatch.setattr(ba, "provider", lambda: "local")
    replies = iter(["Давайте найдём перфораторы.", "Дешевле всего Перфоратор Альфа."])

    def fake_loop(messages: list[Any], buyer: str, events: list[dict[str, Any]], system: str = "") -> None:
        if not events or events[-1]["type"] == "user":
            ba._run_tool("watch_price", {"query": "перфоратор", "max_price": 1}, buyer, events)
        events.append({"type": "assistant", "text": next(replies), "ts": 0})
    monkeypatch.setattr(ba, "_loop_local", fake_loop)
    sid = ba.new_session("bench:t")["session_id"]
    evs = ba.chat(sid, "перфоратор подешевле")
    assert [(e["name"], e["ok"]) for e in evs if e["type"] == "tool"] == [("watch_price", False), ("find_offers", True)]
    assert [e["text"] for e in evs if e["type"] == "assistant"] == ["Дешевле всего Перфоратор Альфа."]


def test_what_the_buyer_already_has_is_not_searched_for() -> None:
    types = ["перфоратор", "бур по бетону", "дрель", "перчатки рабочие"]
    t = "Надо просверлить бетонную стену под полку, перфоратор есть. До 1000 рублей"
    assert need.owned(t, types) == ["перфоратор"] and need.wanted_types(t, types) == []
    assert need.wanted_types("у меня есть дрель, нужен бур по бетону", types) == ["бур по бетону"]
    assert need.owned("Есть ли перфоратор до 5000?", types) == []        # a question about stock
    assert need.owned("перфоратора нет, нужен перфоратор", types) == []


def test_agent_searches_what_goes_with_an_owned_tool(monkeypatch: pytest.MonkeyPatch, env: dict[str, Any]) -> None:
    need._cache.update(at=0.0, types=[])
    monkeypatch.setattr(need, "_ask", lambda prompt: "1, 2")           # the model also offers a perforator
    ba._TURN_TEXT.set("просверлить бетонную стену, перфоратор есть")
    out = ba._run_tool("find_offers", {"query": "перфоратор для бетона"}, "bench:t", [])
    assert out["result"]["understood_as"]["product_types"] == ["бур по бетону"]
    names = [o["name"] for g in out["result"]["shops"] for o in g["offers"]]
    assert names and not any(n.startswith("Перфоратор") for n in names)


def test_english_site_asks_for_english_reply_and_russian_queries(monkeypatch: pytest.MonkeyPatch, env: dict[str, Any]) -> None:
    """The English version (static/i18n.js sends lang=en): the model is told to answer in English and to search in Russian;
    the Russian-only bundle shortcut is skipped. Russian stays the default."""
    monkeypatch.setattr(ba, "provider", lambda: "local")
    seen: list[str] = []

    def fake_loop(messages: list[Any], buyer: str, events: list[dict[str, Any]], system: str = "") -> None:
        seen.append(system)
        ba._run_tool("find_offers", {"query": "перфоратор"}, buyer, events)
        events.append({"type": "assistant", "text": "The best option is Perforator Alfa.", "ts": 0})
        messages.append({"role": "assistant", "content": events[-1]["text"]})
    monkeypatch.setattr(ba, "_loop_local", fake_loop)
    sid = ba.new_session("bench:t")["session_id"]
    evs = ba.chat(sid, "a trimmer, a hose and a speaker for the garden", lang="en")
    assert ba.EN_NOTE in seen[-1] and "английском" in seen[-1]
    assert [e["name"] for e in evs if e["type"] == "tool"] == ["find_offers"]  # not the plan_basket shortcut
    ba.chat(sid, "перфоратор")
    assert ba.EN_NOTE not in seen[-1]
