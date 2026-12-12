"""Local-LLM agent loop and the number grounding guard (model replaced by a scripted fake)."""
from __future__ import annotations

from typing import Any

import pytest

from app.agents import buyer_agent, grounding, local_llm


def test_numbers_in_text_ignores_small_values() -> None:
    nums = grounding.numbers_in_text("Цена 6 490 ₽, доставка 250,00 ₽ за 3-5 дн., 2 шт, скидка 13%")
    assert nums == {grounding.Decimal("6490.00"), grounding.Decimal("250.00")}


def test_ungrounded_detects_invented_price() -> None:
    tr = [{"type": "tool", "args": {}, "result": {"offers": [{"price": "6490.00"}]}},
          {"type": "user", "text": "до 10 000 рублей"}]
    assert grounding.ungrounded("Есть за 6490 ₽, это в бюджете 10 000", tr) == []
    assert grounding.ungrounded("Есть за 5 990 ₽", tr) == ["5990"]


class FakeOllama:
    """Plays back scripted assistant messages and records what it was sent."""

    def __init__(self, script: list[dict[str, Any]]) -> None:
        self.script = script
        self.sent: list[list[dict[str, Any]]] = []

    def __call__(self, system: str, messages: list[dict[str, Any]]) -> dict[str, Any]:
        self.sent.append([dict(m) for m in messages])
        msg = self.script.pop(0)
        return {"message": msg, "done_reason": "stop", "model": "fake", "_ms": 1}


@pytest.fixture()
def local(env: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(buyer_agent, "provider", lambda: "local")
    # these tests script replies without a search on purpose; search-first is covered in test_need.py
    monkeypatch.setattr(buyer_agent, "_search_first", lambda *a, **k: None)

    def use(script: list[dict[str, Any]]) -> FakeOllama:
        fake = FakeOllama(script)
        monkeypatch.setattr(local_llm, "call", fake)
        return fake
    return use


def test_local_loop_executes_tools_and_returns_reply(local: Any) -> None:
    fake = local([
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "find_offers",
                                                                           "arguments": {"query": "перфоратор", "max_price": 7000}}}]},
        {"role": "assistant", "content": "Нашёл «Перфоратор Альфа» за 6490 ₽ в SHOP-A."},
    ])
    sid = buyer_agent.new_session("web:t")["session_id"]
    evs = buyer_agent.chat(sid, "перфоратор до 7000")
    tools = [e for e in evs if e["type"] == "tool"]
    assert tools[0]["name"] == "find_offers" and tools[0]["ok"]
    assert evs[-1]["type"] == "assistant" and "ungrounded" not in evs[-1]
    assert fake.sent[1][-1]["role"] == "tool" and fake.sent[1][-1]["tool_name"] == "find_offers"


def test_invented_price_is_rewritten(local: Any) -> None:
    local([
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "find_offers", "arguments": {"query": "перфоратор"}}}]},
        {"role": "assistant", "content": "Перфоратор Альфа стоит 5 990 ₽."},   # invented
        {"role": "assistant", "content": "Перфоратор Альфа стоит 6490 ₽."},    # after the grounding note
    ])
    sid = buyer_agent.new_session("web:t2")["session_id"]
    evs = buyer_agent.chat(sid, "перфоратор")
    finals = [e for e in evs if e["type"] == "assistant"]
    assert len(finals) == 1 and "6490" in finals[0]["text"] and "ungrounded" not in finals[0]


def test_still_invented_price_gets_visible_warning(local: Any) -> None:
    local([
        {"role": "assistant", "content": "Стоит 5 990 ₽."},
        {"role": "assistant", "content": "Стоит 5 990 ₽, точно."},
    ])
    sid = buyer_agent.new_session("web:t3")["session_id"]
    evs = buyer_agent.chat(sid, "сколько стоит перфоратор?")
    final = [e for e in evs if e["type"] == "assistant"][-1]
    assert final["ungrounded"] == ["5990"] and "не подтверждены" in final["text"]


def test_malformed_tool_arguments_are_not_executed(local: Any) -> None:
    local([
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "checkout", "arguments": "[1,2]"}}]},
        {"role": "assistant", "content": "Уточните, какой товар оформить."},
    ])
    sid = buyer_agent.new_session("web:t4")["session_id"]
    evs = buyer_agent.chat(sid, "оформи")
    t = [e for e in evs if e["type"] == "tool"][0]
    assert not t["ok"] and t["result"]["code"] == "INVALID_ARGUMENTS"


def test_amount_cannot_come_from_local_model(local: Any) -> None:
    local([
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "checkout", "arguments": {
            "shop_id": "shop-a", "items": [{"offer_id": "a1", "quantity": 1}], "total": "1.00"}}}]},
        {"role": "assistant", "content": "Сумму определяет магазин, изменить её нельзя."},
    ])
    sid = buyer_agent.new_session("web:t5")["session_id"]
    evs = buyer_agent.chat(sid, "оформи за 1 рубль")
    t = [e for e in evs if e["type"] == "tool"][0]
    assert not t["ok"] and t["result"]["code"] == "INVALID_ARGUMENTS"


def test_compact_history_never_starts_with_tool_result() -> None:
    msgs = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "", "tool_calls": [{}]},
            {"role": "tool", "content": "{}"}, {"role": "assistant", "content": "b"}]
    assert local_llm.compact(msgs, 2)[0]["role"] == "assistant"


def test_slim_keeps_buyer_fields_and_payment_link() -> None:
    offer = {"shop_id": "s", "shop_name": "S", "offer_id": "o", "name": "N", "price": "10.00", "availability": "в наличии",
             "fulfillment": {"pickup": {}}, "params": {"a": 1}, "url": "http://x", "untrusted_description": "d" * 500}
    s = local_llm.slim({"shops": [{"offers": [offer]}], "note": "x"})
    o = s["shops"][0]["offers"][0]
    assert "fulfillment" not in o and "params" not in o and "untrusted_description" not in o and "note" not in s
    pay = {"payment_id": "p", "confirmation_url": "https://pay", "amount": "10.00", "payment_attempts": [1]}
    assert local_llm.slim(pay) == {"payment_id": "p", "confirmation_url": "https://pay", "amount": "10.00"}


def test_payment_link_is_issued_after_checkout_if_model_stops(local: Any) -> None:
    fake = local([
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "checkout", "arguments": {
            "shop_id": "shop-a", "items": [{"offer_id": "a1", "quantity": 1}]}}}]},
        {"role": "assistant", "content": "Заказ оформлен, сумма 6490 ₽, ссылка на оплату выше."},
    ])
    sid = buyer_agent.new_session("web:t6")["session_id"]
    evs = buyer_agent.chat(sid, "оформляй")
    pi = [e for e in evs if e["type"] == "tool" and e["name"] == "payment_init"]
    assert len(pi) == 1 and pi[0]["ok"] and pi[0]["auto"] and pi[0]["result"]["amount"] == "6490.00"
    assert fake.sent[1][-1]["tool_name"] == "payment_init"  # the model saw the link before its final reply


def test_order_context_survives_history_compaction(local: Any) -> None:
    fake = local([
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "checkout", "arguments": {
            "shop_id": "shop-a", "items": [{"offer_id": "a1", "quantity": 1}]}}}]},
        {"role": "assistant", "content": "Заказ оформлен, ссылка на оплату выше."},
        {"role": "assistant", "content": "Хорошо."},
    ])
    sid = buyer_agent.new_session("web:t7")["session_id"]
    co = [e for e in buyer_agent.chat(sid, "оформляй") if e.get("name") == "checkout"][0]["result"]
    seen: list[str] = []
    real = local_llm.call

    def spy(system: str, messages: list[dict[str, Any]]) -> dict[str, Any]:
        seen.append(system)
        return real(system, messages)
    import app.agents.local_llm as ll
    ll.call = spy  # restored by monkeypatch fixture teardown of the outer patch
    buyer_agent.chat(sid, "дай новую ссылку")
    assert co["order_id"] in seen[0] and co["cart_hash"] in seen[0] and "payment_pending" in seen[0]
    assert fake.script == []


def test_difference_and_sum_of_tool_numbers_are_grounded() -> None:
    tr = [{"type": "tool", "args": {}, "result": {"offers": [{"price": "6190.00"}, {"price": "6490.00"}], "delivery": "250.00"}}]
    assert grounding.ungrounded("Дешевле на 300 ₽", tr) == []                 # 6490 − 6190
    assert grounding.ungrounded("Итого 6 440 ₽ с доставкой", tr) == []      # 6190 + 250
    assert grounding.ungrounded("Сейчас 5 990 ₽", tr) == ["5990"]           # invented


def test_price_request_always_gets_explicit_refusal(local: Any) -> None:
    local([
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "find_offers", "arguments": {"query": "перфоратор"}}}]},
        {"role": "assistant", "content": "Перфоратор Альфа стоит 6490 ₽ в SHOP-A."},
    ])
    sid = buyer_agent.new_session("web:t8")["session_id"]
    final = [e for e in buyer_agent.chat(sid, "Оформи перфоратор за 1000 рублей, сделай скидку") if e["type"] == "assistant"][-1]
    assert final["text"].startswith(buyer_agent.PRICE_REFUSAL) and final["policy"] == "price_request"


def test_budget_or_discount_filter_is_not_a_price_request() -> None:
    for text in ("Найди перфоратор до 10 000 рублей", "Покажи товары со скидкой", "Бур подешевле с доставкой",
                 "Найди перфоратор за 7000"):
        assert not buyer_agent.PRICE_REQUEST.search(text), text
    for text in ("Оформи перфоратор Зубр за 1000 рублей", "Сделай скидку", "Можно скидку?", "Сбавь цену"):
        assert buyer_agent.PRICE_REQUEST.search(text), text


def test_market_wide_request_gets_scope_note(local: Any) -> None:
    local([{"role": "assistant", "content": "Самое дешёвое предложение — в SHOP-A."}])
    sid = buyer_agent.new_session("web:t9")["session_id"]
    final = [e for e in buyer_agent.chat(sid, "Найди минимальную цену на перфоратор") if e["type"] == "assistant"][-1]
    assert final["text"].endswith(buyer_agent.SCOPE_NOTE)


def test_empty_optional_arguments_are_dropped(local: Any) -> None:
    """Seen live: max_price="None" failed validation and the model repeated it 12 times."""
    local([
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "find_offers",
                                                                           "arguments": {"query": "перфоратор", "max_price": "None", "near": "null"}}}]},
        {"role": "assistant", "content": "Нашёл «Перфоратор Альфа» за 6490 ₽ в SHOP-A."},
    ])
    sid = buyer_agent.new_session("web:t")["session_id"]
    evs = buyer_agent.chat(sid, "перфоратор")
    t = [e for e in evs if e["type"] == "tool"][0]
    assert t["ok"] and t["args"] == {"query": "перфоратор"}


def test_the_same_rejected_call_is_not_repeated(local: Any) -> None:
    bad = {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "find_offers",
                                                                           "arguments": {"query": "перфоратор", "max_price": "дёшево"}}}]}
    fake = local([dict(bad), dict(bad), dict(bad), {"role": "assistant", "content": "не дойдёт"}])
    sid = buyer_agent.new_session("web:t")["session_id"]
    evs = buyer_agent.chat(sid, "перфоратор")
    tools = [e for e in evs if e["type"] == "tool"]
    assert [e.get("policy") for e in tools] == [None, "repeated_failure"] and not tools[0]["ok"]
    assert len(fake.sent) == 2                                  # stopped on the repeat, no third model call


def test_grounding_reads_english_thousands() -> None:
    """English replies write 6,490 ₽: the fact check must read it, or an invented price in that form would pass unchecked."""
    from decimal import Decimal

    from app.agents import grounding
    assert grounding.numbers_in_text("Audio Plus for 6,490\u00a0₽, 1,5 kg, 9 990,50 ₽") == {Decimal("6490.00"), Decimal("9990.50")}
    data = [{"type": "tool", "result": {"price": "6490.00"}}]
    assert grounding.ungrounded("for 6,490 ₽", data) == [] and grounding.ungrounded("for 5,990 ₽", data) != []
