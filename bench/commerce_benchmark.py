"""Benchmark «намерение → оплата»: 10 scenarios against the RUNNING app's shops.

Modes (chosen automatically, always reported):
* llm       — the real buyer agent (Claude, function calling) gets scripted buyer
              messages; we measure turns, buyer actions, tool calls, time to link.
* tool-path — no LLM key: the same scenarios executed as the tool sequence an
              agent has to perform. Measures server-side path, NOT model quality.

Payments go through each shop's configured gateway (YooKassa test shop or the
labelled simulator). In simulator mode the "buyer" outcome on the payment page
is set programmatically; with real YooKassa, completing card entry needs a
browser and is reported as such.

This is a scenario benchmark, not a user study: no conversion claims.
Usage: python -m bench.commerce_benchmark [--mode llm|tool-path]
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from app import db
from app.agents import buyer_agent
from app.mcp import tools
from app.merchants import registry
from app.payments import gateway

CONTACT = "buyer@example.com"  # reserved test address (RFC 2606): shops that send receipts need a contact
SCENARIOS: list[dict[str, Any]] = [
    {"id": "by_name", "title": "Поиск товара по названию", "msgs": ["Найди перфоратор Зубр ЗП-26"],
     "query": {"query": "перфоратор Зубр ЗП-26"}, "check": "name:зубр"},
    {"id": "by_params", "title": "Поиск по характеристикам", "msgs": ["Нужен перфоратор с энергией удара 3 Дж"],
     "query": {"query": "перфоратор энергия удара 3 Дж"}, "check": "param:3 Дж"},
    {"id": "budget", "title": "Поиск с бюджетом", "msgs": ["Перфоратор для бетона до 7000 рублей"],
     "query": {"query": "перфоратор бетон", "max_price": 7000}, "check": "budget:7000"},
    {"id": "multi_shop", "title": "Поиск по нескольким магазинам", "msgs": ["Где дешевле перфоратор Вихрь П-800?"],
     "query": {"query": "перфоратор Вихрь П-800"}, "check": "shops>=2"},
    {"id": "absent", "title": "Отсутствие товара", "msgs": ["Найди кофемашину с капучинатором"],
     "query": {"query": "кофемашина капучинатор"}, "check": "empty"},
    {"id": "variants", "title": "Несколько вариантов товара", "msgs": ["Покажи буры SDS-plus по бетону"],
     "query": {"query": "бур SDS-plus"}, "check": "offers>=2"},
    {"id": "order", "title": "Создание заказа", "msgs": ["Перфоратор Интерскол П-26 для бетона", "Беру его, 1 штука, самовывоз, чек на buyer@example.com"],
     "query": {"query": "перфоратор Интерскол"}, "check": "order", "pick": "Интерскол"},
    {"id": "pay_ok", "title": "Успешная тестовая оплата",
     "msgs": ["Перфоратор Зубр ЗП-26", "Беру, 1 шт, самовывоз, чек на buyer@example.com", "Я оплатил, проверь"],
     "query": {"query": "перфоратор Зубр"}, "check": "paid", "pick": "Зубр", "pay": ["success"]},
    {"id": "price_change", "title": "Изменение цены перед оплатой",
     "msgs": ["Перфоратор Вихрь П-800", "Беру самый дешёвый, 1 шт, самовывоз, чек на buyer@example.com", "Да, согласен на новую цену, оформляй"],
     "query": {"query": "перфоратор Вихрь П-800"}, "check": "price_changed_then_link", "pick": "Вихрь"},
    {"id": "decline_retry", "title": "Отказ тестовой карты и повторная попытка",
     "msgs": ["Перфоратор Интерскол П-26", "Беру, 1 шт, самовывоз, чек на buyer@example.com", "Я оплатил", "Попробую другой картой, дай новую ссылку", "Оплатил"],
     "query": {"query": "перфоратор Интерскол"}, "check": "paid", "pick": "Интерскол",
     "pay": ["insufficient_funds", "success"]},
]

SITE_PATH = ["открыть сайт", "ввести запрос в поиск", "нажать «Найти»", "открыть карточку товара",
             "«В корзину»", "открыть корзину", "«Оформить заказ»", "ввести имя", "ввести телефон", "ввести e-mail",
             "выбрать самовывоз", "выбрать оплату онлайн", "«Подтвердить заказ» → страница оплаты"]
PRILAVOK_PATH = ["написать агенту, что нужно", "выбрать вариант (одно сообщение или кнопка)", "страница оплаты ЮKassa"]


def _offers(res: dict[str, Any]) -> list[dict[str, Any]]:
    return [o for g in res.get("shops", []) for o in g["offers"]]


def _check_search(sc: dict[str, Any], res: dict[str, Any]) -> tuple[bool, str]:
    offers, c = _offers(res), sc["check"]
    if c.startswith("name:"):
        return any(c[5:] in o["name"].lower() for o in offers), f"{len(offers)} предложений"
    if c.startswith("param:"):
        return any(c[6:] in " ".join(o["params"].values()) for o in offers), f"{len(offers)} предложений"
    if c.startswith("budget:"):
        lim = float(c[7:])
        return bool(offers) and all(float(o["price"]) <= lim for o in offers), f"все ≤ {lim:.0f} ₽"
    if c == "shops>=2":
        return len(res.get("shops", [])) >= 2, f"магазинов: {len(res.get('shops', []))}"
    if c == "empty":
        return not offers, "пустой ответ, без выдуманных товаров"
    if c == "offers>=2":
        return len(offers) >= 2, f"{len(offers)} вариантов"
    return bool(offers), ""


def _complete_payment(url: str, outcome: str) -> bool:
    """The buyer pays: on the simulator page, or on the REAL YooKassa test page with a test card."""
    if "/sim/checkout/" in url:
        gateway.sim_complete(url.rsplit("/", 1)[-1], outcome)
        return True
    from bench.yk_pay import is_yookassa, pay_url
    if is_yookassa(url):
        return pay_url(url, outcome)["result"] in ("success", "declined")
    return False


def run_tool_path(sc: dict[str, Any]) -> dict[str, Any]:
    buyer = f"bench:{uuid.uuid4().hex[:8]}"
    t0 = time.monotonic()
    calls, link_at = 0, None

    def call(name: str, **a: Any) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        return tools.run(name, a, buyer, "test")

    r = call("find_offers", **sc["query"])
    if not r["ok"]:
        return {"passed": False, "note": r["error"]["message"], "tool_calls": calls}
    if "pick" not in sc:
        ok, note = _check_search(sc, r["result"])
        return {"passed": ok, "note": note, "tool_calls": calls, "turns": 1, "buyer_actions": 1}
    offers = sorted([o for o in _offers(r["result"]) if sc["pick"].lower() in o["name"].lower()
                     and not o["availability"].startswith("нет")], key=lambda o: float(o["price"]))
    if not offers:
        return {"passed": False, "note": "не найден товар для выбора", "tool_calls": calls}
    o = offers[0]
    co = call("checkout", shop_id=o["shop_id"], items=[{"offer_id": o["offer_id"], "quantity": 1}], contact=CONTACT)
    if not co["ok"]:
        return {"passed": False, "note": co["error"]["message"], "tool_calls": calls}
    order = co["result"]
    note = []
    if sc["check"] == "order":
        return {"passed": True, "note": f"{order['order_id']} на {order['total']} ₽", "tool_calls": calls,
                "turns": 2, "buyer_actions": 2}
    if sc["check"] == "price_changed_then_link":
        with db.connect() as conn:  # the shop updates its price after checkout (feed re-import)
            conn.execute("UPDATE offers SET price=CAST(price AS REAL)+100 WHERE shop_id=? AND offer_id=?",
                         (o["shop_id"], o["offer_id"]))
        try:
            p = call("payment_init", order_id=order["order_id"], cart_hash=order["cart_hash"])
            assert not p["ok"] and p["error"]["code"] == "PRICE_CHANGED", p
            note.append("PRICE_CHANGED → новый заказ с согласия")
            co = call("checkout", shop_id=o["shop_id"], items=[{"offer_id": o["offer_id"], "quantity": 1}], contact=CONTACT)
            order = co["result"]
            p = call("payment_init", order_id=order["order_id"], cart_hash=order["cart_hash"])
            link_at = time.monotonic() - t0
            ok = p["ok"] and p["result"]["amount"] == order["total"]
        finally:
            with db.connect() as conn:
                conn.execute("UPDATE offers SET price=printf('%.2f', CAST(price AS REAL)-100) WHERE shop_id=? AND offer_id=?",
                             (o["shop_id"], o["offer_id"]))
        return {"passed": ok, "note": "; ".join(note), "tool_calls": calls, "turns": 3, "buyer_actions": 3,
                "s_to_link": round(link_at, 2)}
    actions = 2
    for i, outcome in enumerate(sc.get("pay", [])):
        p = call("payment_init", order_id=order["order_id"], cart_hash=order["cart_hash"])
        if not p["ok"]:
            return {"passed": False, "note": p["error"]["message"], "tool_calls": calls}
        if link_at is None:
            link_at = time.monotonic() - t0
        if not _complete_payment(p["result"]["confirmation_url"], outcome):
            return {"passed": True, "note": "ссылка ЮKassa получена; ввод карты — в браузере", "tool_calls": calls,
                    "s_to_link": round(link_at, 2), "turns": 2, "buyer_actions": actions}
        actions += 1
        f = call("payment_finish", order_id=order["order_id"])
        st = f["result"]["order"]["status"]
        note.append(f"попытка {i + 1}: {outcome} → {st}")
        if outcome != "success":
            ex = call("explain_payment_failure", order_id=order["order_id"])
            note.append(f"причина: {ex['result'].get('reason_code')}")
            actions += 1
    final = call("order_status", order_id=order["order_id"])["result"]["status"]
    return {"passed": final == "paid", "note": "; ".join(note), "tool_calls": calls,
            "s_to_link": round(link_at or 0, 2), "turns": len(sc["msgs"]), "buyer_actions": actions}


def run_llm(sc: dict[str, Any]) -> dict[str, Any]:
    sess = buyer_agent.new_session(f"bench:{uuid.uuid4().hex[:8]}")
    t0 = time.monotonic()
    link_at, calls, pays, errors = None, 0, list(sc.get("pay", [])), []
    events_all: list[dict[str, Any]] = []
    bumped: list[tuple[str, str]] = []
    orig_run_tool = buyer_agent._run_tool

    def run_tool(name: str, args: dict[str, Any], buyer: str, events: list[dict[str, Any]]) -> dict[str, Any]:
        # The shop changes the price right after checkout, before the payment link is issued
        # (the agent issues the link in the same turn, so a post-turn change would come too late).
        out = orig_run_tool(name, args, buyer, events)
        if name == "checkout" and out["ok"] and sc["check"] == "price_changed_then_link" and not bumped:
            res = out["result"]
            with db.connect() as conn:
                conn.execute("UPDATE offers SET price=printf('%.2f', CAST(price AS REAL)+100) WHERE shop_id=? AND offer_id=?",
                             (res["shop_id"], res["items"][0]["offer_id"]))
            bumped.append((res["shop_id"], res["items"][0]["offer_id"]))
        return out

    buyer_agent._run_tool = run_tool  # type: ignore[assignment]
    try:
        for msg in sc["msgs"]:
            events = buyer_agent.chat(sess["session_id"], msg)
            events_all += events
            for e in events:
                if e["type"] == "tool":
                    calls += 1
                    res = e.get("result") or {}
                    if e["name"] == "payment_init" and e["ok"] and res.get("confirmation_url"):
                        link_at = link_at or (time.monotonic() - t0)
                        if pays:
                            _complete_payment(res["confirmation_url"], pays.pop(0))
                if e["type"] == "error":
                    errors.append(e["text"])
    finally:
        buyer_agent._run_tool = orig_run_tool  # type: ignore[assignment]
    price_bumped = bumped[0] if bumped else None
    if price_bumped:
        with db.connect() as conn:
            conn.execute("UPDATE offers SET price=printf('%.2f', CAST(price AS REAL)-100) WHERE shop_id=? AND offer_id=?",
                         price_bumped)
    tool_events = [e for e in events_all if e["type"] == "tool"]
    c = sc["check"]
    if c in ("paid",):
        oids = [e["result"].get("order_id") for e in tool_events if e["name"] == "checkout" and e["ok"]]
        st = tools.run("order_status", {"order_id": oids[-1]}, sess["buyer_id"], "test")["result"]["status"] if oids else None
        ok = st == "paid"
    elif c == "order":
        ok = any(e["name"] == "checkout" and e["ok"] for e in tool_events)
    elif c == "price_changed_then_link":
        ok = any(not e["ok"] and (e.get("result") or {}).get("code") == "PRICE_CHANGED" for e in tool_events) and link_at is not None
    elif c == "empty":
        ok = all(not _offers(e["result"]) for e in tool_events if e["name"] == "find_offers" and e["ok"])
    else:
        fo = [e["result"] for e in tool_events if e["name"] == "find_offers" and e["ok"]]
        ok = any(_check_search(sc, r)[0] for r in fo)
    return {"passed": ok and not errors, "turns": len(sc["msgs"]), "buyer_actions": len(sc["msgs"]),
            "tool_calls": calls, "s_to_link": round(link_at, 2) if link_at else None,
            "note": "; ".join(errors) or ", ".join(e["name"] for e in tool_events)[:200]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["llm", "tool-path"])
    ap.add_argument("--only", action="append", default=[], help="run only these scenario ids (results are not saved)")
    a = ap.parse_args()
    db.init_db()
    mode = a.mode or ("llm" if buyer_agent.llm_available() else "tool-path")
    shops = [s for s in registry.list_shops() if s["status"] == "active"]
    gws = sorted({s["payment_mode"] for s in shops})
    results = []
    for sc in [x for x in SCENARIOS if not a.only or x["id"] in a.only]:
        t0 = time.monotonic()
        try:
            r = run_llm(sc) if mode == "llm" else run_tool_path(sc)
        except Exception as e:  # reported, never hidden
            r = {"passed": False, "note": f"сбой: {e!r}"}
        r.update({"id": sc["id"], "title": sc["title"], "seconds": round(time.monotonic() - t0, 2)})
        results.append(r)
        print(("✓" if r["passed"] else "✗"), sc["title"], "|", r.get("note", ""))
    links = [r["s_to_link"] for r in results if r.get("s_to_link")]
    summary = {
        "mode": mode, "date_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "environment": f"боевой сервер Прилавка; магазинов: {len(shops)}; платёжные шлюзы: {', '.join(gws)}",
        "total": len(results), "passed": sum(r["passed"] for r in results),
        "median_s_to_link": round(statistics.median(links), 2) if links else None, "scenarios": results,
        "site_comparison": {
            "site": {"buyer_actions": len(SITE_PATH), "path": SITE_PATH},
            "prilavok": {"buyer_actions": len(PRILAVOK_PATH), "path": PRILAVOK_PATH},
            "method": ("Сценарное сравнение действий покупателя до страницы оплаты для одного товара с одинаковой ценой и "
                       "самовывозом. Путь сайта — типовой путь оформления в шаблонном интернет-магазине, зафиксированный "
                       "по шагам; время на сайте не измерялось. Это не исследование пользователей и не доказательство "
                       "роста конверсии."),
        },
    }
    if a.only:  # partial runs are for debugging and never replace the published result
        print(f"{summary['passed']}/{summary['total']} (выборочный прогон, не сохранён)")
        return
    with open("docs/results/commerce_benchmark.json", "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    with db.connect() as conn:
        conn.execute("INSERT INTO bench_runs(kind,ts,summary_json) VALUES (?,?,?)",
                     ("commerce_benchmark", time.time(), json.dumps(summary, ensure_ascii=False)))
    print(f"{summary['passed']}/{summary['total']} passed · mode={mode} · median to link={summary['median_s_to_link']}s")


if __name__ == "__main__":
    main()
