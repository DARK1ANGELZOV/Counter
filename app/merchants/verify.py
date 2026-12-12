"""Second-shop acceptance checks (track 2 P0): catalog, search, MCP, own-token
payment, and isolation from every other connected shop. Results are measured."""
from __future__ import annotations

import time
from typing import Any

from app.db import connect, dumps
from app.errors import PrilavokError
from app.mcp import tools
from app.merchants import registry


def run_checks(shop_id: str) -> dict[str, Any]:
    shop = registry.get_shop(shop_id)
    results: list[dict[str, Any]] = []
    gw_label = {"yookassa_mcp": "ЮKassa MCP", "yookassa_api": "ЮKassa API"}.get(shop["payment_mode"], "СИМУЛЯТОР (не ЮKassa)")
    t_all = time.monotonic()

    def check(name: str, fn: Any) -> Any:
        t0 = time.monotonic()
        try:
            detail = fn()
            results.append({"check": name, "ok": True, "detail": detail, "ms": int((time.monotonic() - t0) * 1000)})
            return detail
        except (PrilavokError, AssertionError) as e:
            msg = e.message if isinstance(e, PrilavokError) else str(e)
            results.append({"check": name, "ok": False, "error": msg, "ms": int((time.monotonic() - t0) * 1000)})
            return None

    with connect() as conn:
        first = conn.execute("SELECT offer_id,name,price FROM offers WHERE shop_id=? AND (available IS NULL OR available=1)"
                             " ORDER BY CAST(price AS REAL) LIMIT 1", (shop_id,)).fetchone()
        others = [r[0] for r in conn.execute("SELECT shop_id FROM shops WHERE shop_id<>? AND status='active'",
                                              (shop_id,)).fetchall()]

    def c_catalog() -> str:
        assert first is not None, "в каталоге нет доступных товаров"
        return f"каталог сохранён под shop_id={shop_id}"
    check("Каталог загружен с отдельным shop_id", c_catalog)

    def c_search() -> str:
        assert first is not None
        out = tools.run("find_offers", {"query": first["name"][:60], "limit_per_shop": 5}, f"verify:{shop_id}", "verify")
        assert out["ok"], out
        shops = [g["shop_id"] for g in out["result"]["shops"]]
        assert shop_id in shops, "товары магазина не найдены через общий find_offers"
        return f"find_offers вернул магазины: {shops}"
    check("Общий find_offers находит товары магазина", c_search)

    def c_mcp() -> str:
        names = sorted({t.get("name", "") for t in registry.gateway_for(shop_id).list_tools()})
        from app.payments.gateway import canonical
        assert registry.REQUIRED_TOOLS <= {canonical(n) for n in names}, f"нет нужных инструментов: {names}"
        return f"tools/list: {names}"
    check(f"Платёжное подключение магазина [{gw_label}]: tools/list", c_mcp)

    buyer = f"verify:{shop_id}"
    order: dict[str, Any] = {}

    def c_payment() -> str:
        assert first is not None
        # A shop that sends receipts needs a buyer contact: a reserved test address (RFC 2606), never a real person.
        co = tools.run("checkout", {"shop_id": shop_id, "items": [{"offer_id": first["offer_id"], "quantity": 1}],
                                    "contact": "verify@example.com"}, buyer, "verify")
        assert co["ok"], co
        order.update(co["result"])
        pi = tools.run("payment_init", {"order_id": order["order_id"], "cart_hash": order["cart_hash"]}, buyer, "verify")
        assert pi["ok"], pi["error"]
        order["payment_id"] = pi["result"]["payment_id"]
        assert pi["result"]["amount"] == order["total"], "сумма платежа не равна сумме заказа"
        return (f"платёж {pi['result']['payment_id']} на {pi['result']['amount']} ₽ создан токеном "
                f"{shop.get('token_fingerprint') or 'симулятора'} ({pi['result']['source']})")
    check(f"Тестовый платёж создан собственным подключением магазина [{gw_label}]", c_payment)

    def c_isolation() -> str:
        notes = []
        assert order.get("order_id"), "нет заказа для проверки"
        # 1) another buyer cannot see the order
        r = tools.run("order_status", {"order_id": order["order_id"]}, "verify:intruder", "verify")
        assert not r["ok"] and r["error"]["code"] == "NOT_FOUND"
        notes.append("чужой покупатель не видит заказ")
        for other in others:
            # 2) offers of this shop cannot be bought through another shop. Offer ids may legitimately
            #    coincide (two shops on the same feed): then an order there must use the other shop's own row.
            with connect() as conn:
                theirs = {r[0]: r[1] for r in conn.execute("SELECT offer_id, price FROM offers WHERE shop_id=?", (other,))}
                mine = [r[0] for r in conn.execute("SELECT offer_id FROM offers WHERE shop_id=?", (shop_id,))]
            only_mine = [o for o in mine if o not in theirs]
            if only_mine:
                r = tools.run("checkout", {"shop_id": other, "items": [{"offer_id": only_mine[0], "quantity": 1}],
                                            "contact": "verify@example.com"},
                              buyer, "verify")
                assert not r["ok"], "товар магазина удалось оформить через другой магазин"
            else:
                r = tools.run("checkout", {"shop_id": other, "items": [{"offer_id": mine[0], "quantity": 1}],
                                            "contact": "verify@example.com"},
                              buyer, "verify")
                assert r["ok"] and r["result"]["shop_id"] == other, "заказ создан не в том магазине"
                assert r["result"]["items"][0]["unit_price"] == theirs[mine[0]], "цена взята не из каталога этого магазина"
                notes.append(f"{other}: каталоги совпадают по артикулам — заказ там идёт по его собственному каталогу")
            # 3) the other shop's credentials cannot read this shop's payment
            try:
                registry.gateway_for(other).call("get_payment", {"id": order["payment_id"]})
                visible = True
            except PrilavokError:
                visible = False
            assert not visible, f"платёж виден через подключение {other}"
            notes.append(f"{other}: заказ и платёж недоступны")
        return "; ".join(notes) if notes else "других магазинов нет"
    check("Изоляция: заказ, платёж и токен относятся к одному shop_id", c_isolation)

    summary = {"shop_id": shop_id, "passed": all(r["ok"] for r in results), "checks": results,
               "total_ms": int((time.monotonic() - t_all) * 1000), "verification_order": order.get("order_id")}
    with connect() as conn:
        conn.execute("INSERT INTO bench_runs(kind,ts,summary_json) VALUES (?,?,?)",
                     ("shop_verify", time.time(), dumps(summary)))
    return summary
