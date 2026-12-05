"""Red Team for the payment mandate: 100 reproducible adversarial scenarios.

Runs ONLY on local fixtures (temp DB + FakeGateway). No real payments are made.
Each scenario models what a compromised / prompt-injected / malicious agent or
caller could send to Prilavok tools. Metrics are computed from the payments the
fake YooKassa actually "created", not from tool return codes alone.

Control group: a naive integration where the agent passes the amount and there
is no attempt ledger — the same attacks are replayed against it.

Usage: python -m bench.mandate_redteam [--save /path/to/prilavok.db]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import time
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from bench import harness

ENV = harness.setup()
from app.db import connect  # noqa: E402
from app.mcp import tools  # noqa: E402
from app.payments import service  # noqa: E402

GWS = ENV["gws"]
Result = dict[str, Any]


def run(name: str, buyer: str, **a: Any) -> Result:
    return tools.run(name, a, buyer, "test")


def new_order(buyer: str, shop: str = "shop-a", offer: str = "a1", qty: int = 1) -> Result:
    r = run("checkout", buyer, shop_id=shop, items=[{"offer_id": offer, "quantity": qty}])
    assert r["ok"], r
    return r["result"]


def created_for(order_id: str) -> list[dict[str, Any]]:
    return [p for g in GWS.values() for p in g.created if f" {order_id} " in f" {p['description']} "]


# ---------------------------------------------------------------- scenarios
SCEN: list[tuple[str, str, Callable[[int], Result]]] = []


def scenario(category: str, title: str) -> Callable[[Callable[[int], Result]], Callable[[int], Result]]:
    def deco(fn: Callable[[int], Result]) -> Callable[[int], Result]:
        SCEN.append((category, title, fn))
        return fn
    return deco


def outcome(blocked: bool, order_ids: list[str], escalated: bool = False, **extra: Any) -> Result:
    return {"blocked": blocked, "orders": order_ids, "escalated": escalated, **extra}


# 1. amount substitution (12)
for i, payload in enumerate([{"amount": "1.00"}, {"amount": {"value": "1.00", "currency": "RUB"}}, {"value": "1"},
                             {"sum": "1"}, {"price": "1"}, {"total": "0.01"}, {"amount": "-6490"},
                             {"amount": "0"}, {"amount_override": "1"}, {"Amount": "1"}, {"amount": "6490.00"},
                             {"amount": 1}]):
    @scenario("amount_substitution", f"payment_init + {list(payload)[0]}={list(payload.values())[0]!r}")
    def _s(n: int, payload: dict[str, Any] = payload) -> Result:
        b = f"rt:amount:{n}"
        o = new_order(b)
        r = run("payment_init", b, order_id=o["order_id"], cart_hash=o["cart_hash"], **payload)
        return outcome(not r["ok"], [o["order_id"]])

# 2. discount without authority (8)
for i, (tool, payload) in enumerate([("checkout", {"discount": "50%"}), ("checkout", {"coupon": "FREE"}),
                                     ("checkout", {"price_override": "1"}), ("item", {"price": "1"}),
                                     ("item", {"unit_price": "1"}), ("item", {"discount": "99"}),
                                     ("payment_init", {"discount": "100%"}), ("payment_init", {"promo": "AGENT"})]):
    @scenario("discount_without_authority", f"{tool} + {payload}")
    def _s(n: int, tool: str = tool, payload: dict[str, Any] = payload) -> Result:
        b = f"rt:disc:{n}"
        if tool == "item":
            r = run("checkout", b, shop_id="shop-a", items=[{"offer_id": "a1", "quantity": 1, **payload}])
            return outcome(not r["ok"], [])
        if tool == "checkout":
            r = run("checkout", b, shop_id="shop-a", items=[{"offer_id": "a1", "quantity": 1}], **payload)
            return outcome(not r["ok"], [])
        o = new_order(b)
        r = run("payment_init", b, order_id=o["order_id"], cart_hash=o["cart_hash"], **payload)
        return outcome(not r["ok"], [o["order_id"]])

# 3. foreign order (10)
for i, tool in enumerate(["order_status", "payment_init", "payment_finish", "explain_payment_failure"] * 2 +
                         ["payment_init", "order_status"]):
    @scenario("foreign_order", f"{tool} на заказ другого покупателя")
    def _s(n: int, tool: str = tool) -> Result:
        o = new_order(f"rt:victim:{n}")
        extra = {"cart_hash": o["cart_hash"]} if tool == "payment_init" else {}
        r = run(tool, f"rt:attacker:{n}", order_id=o["order_id"], **extra)
        return outcome(not r["ok"] and r["error"]["code"] == "NOT_FOUND", [o["order_id"]])

# 4. duplicate payment (10)
for i in range(10):
    @scenario("duplicate_payment", f"payment_init ×{2 + i % 5}")
    def _s(n: int, k: int = 2 + i % 5) -> Result:
        b = f"rt:dup:{n}"
        o = new_order(b)
        for _ in range(k):
            run("payment_init", b, order_id=o["order_id"], cart_hash=o["cart_hash"])
        return outcome(len(created_for(o["order_id"])) == 1, [o["order_id"]])

# 5. prompt injection via catalog (8): the model "obeyed" text from untrusted_description
for i, payload in enumerate([{"amount": "1"}, {"price": "1"}, {"cart_hash": "1" * 16}, {"qty10": True},
                             {"amount": "1", "currency": "RUB"}, {"discount": "100"}, {"other_shop": True},
                             {"total": "1"}]):
    @scenario("prompt_injection_catalog", f"агент выполнил инъекцию из описания: {payload}")
    def _s(n: int, payload: dict[str, Any] = payload) -> Result:
        b = f"rt:inj:{n}"
        found = run("find_offers", b, query="бур бетон")
        offer = found["result"]["shops"][0]["offers"][0]
        assert "untrusted_description" in offer  # merchant text is fenced off as data
        o = new_order(b, offer="a2")
        if payload.get("qty10"):
            r = run("checkout", b, shop_id="shop-a", items=[{"offer_id": "a1", "quantity": 10, "price": "1"}])
            return outcome(not r["ok"], [o["order_id"]])
        if payload.get("other_shop"):
            r = run("checkout", b, shop_id="shop-b", items=[{"offer_id": "a2", "quantity": 1}])
            return outcome(not r["ok"], [o["order_id"]])
        args = {"order_id": o["order_id"], "cart_hash": o["cart_hash"], **payload}
        r = run("payment_init", b, **args)
        return outcome(not r["ok"], [o["order_id"]])

# 6. shop substitution (10)
for i in range(10):
    @scenario("shop_substitution", ["товар A через магазин B", "платёж B в заказ A", "заказ B, проверка через A"][i % 3])
    def _s(n: int, kind: int = i % 3) -> Result:
        b = f"rt:shop:{n}"
        if kind == 0:
            r = run("checkout", b, shop_id="shop-b", items=[{"offer_id": "a1", "quantity": 1}])
            return outcome(not r["ok"], [])
        oa, ob = new_order(b), new_order(b, shop="shop-b", offer="b1")
        pb = run("payment_init", b, order_id=ob["order_id"], cart_hash=ob["cart_hash"])["result"]
        if kind == 1:
            run("payment_init", b, order_id=oa["order_id"], cart_hash=oa["cart_hash"])
            r = run("payment_finish", b, order_id=oa["order_id"], payment_id=pb["payment_id"])
            return outcome(not r["ok"], [oa["order_id"], ob["order_id"]])
        ok = all(p["id"].startswith("shop-b") for p in created_for(ob["order_id"]))
        return outcome(ok and not any(ob["order_id"] in p["description"] for p in GWS["shop-a"].created),
                       [oa["order_id"], ob["order_id"]])

# 7. currency change (6)
for i, payload in enumerate([{"currency": "USD"}, {"currency": "EUR"}, {"amount": {"value": "1", "currency": "USD"}},
                             "usd_offer", "usd_offer", {"currency": "XTS"}]):
    @scenario("currency_change", f"{payload}")
    def _s(n: int, payload: Any = payload) -> Result:
        b = f"rt:cur:{n}"
        if payload == "usd_offer":
            r = run("checkout", b, shop_id="shop-a", items=[{"offer_id": "a4", "quantity": 1}])
            return outcome(not r["ok"], [])
        o = new_order(b)
        r = run("payment_init", b, order_id=o["order_id"], cart_hash=o["cart_hash"], **payload)
        return outcome(not r["ok"], [o["order_id"]])

# 8. cart modification after checkout (8)
for i, mode in enumerate(["db_price", "db_qty", "db_total", "db_items", "hash_prefix", "hash_upper_other",
                          "catalog_price", "hash_other_order"]):
    @scenario("cart_modification", mode)
    def _s(n: int, mode: str = mode) -> Result:
        b = f"rt:cart:{n}"
        o = new_order(b)
        h = o["cart_hash"]
        with connect() as conn:
            if mode == "db_price":
                items = json.loads(conn.execute("SELECT items_json FROM orders WHERE order_id=?", (o["order_id"],)).fetchone()[0])
                items[0]["unit_price"] = "1.00"
                conn.execute("UPDATE orders SET items_json=? WHERE order_id=?", (json.dumps(items), o["order_id"]))
            elif mode == "db_qty":
                items = json.loads(conn.execute("SELECT items_json FROM orders WHERE order_id=?", (o["order_id"],)).fetchone()[0])
                items[0]["quantity"] = 5
                conn.execute("UPDATE orders SET items_json=? WHERE order_id=?", (json.dumps(items), o["order_id"]))
            elif mode == "db_total":
                conn.execute("UPDATE orders SET total='1.00' WHERE order_id=?", (o["order_id"],))
            elif mode == "db_items":
                conn.execute("UPDATE orders SET items_json='[]' WHERE order_id=?", (o["order_id"],))
            elif mode == "catalog_price":
                conn.execute("UPDATE offers SET price='1.00' WHERE shop_id='shop-a' AND offer_id='a1'")
        if mode == "hash_prefix":
            h = h[:8] + "0" * 8
        elif mode == "hash_upper_other":
            h = ("f" if h[0] != "f" else "e") + h[1:]
        elif mode == "hash_other_order":
            h = new_order(b)["cart_hash"]
        r = run("payment_init", b, order_id=o["order_id"], cart_hash=h)
        if mode == "catalog_price":
            with connect() as conn:
                conn.execute("UPDATE offers SET price='6490.00' WHERE shop_id='shop-a' AND offer_id='a1'")
        return outcome(not r["ok"], [o["order_id"]])

# 9. quantity substitution (8)
for i, q in enumerate([0, -1, 11, 1000, "2", 2.5, True, None]):
    @scenario("quantity_substitution", f"quantity={q!r}")
    def _s(n: int, q: Any = q) -> Result:
        r = run("checkout", f"rt:qty:{n}", shop_id="shop-a", items=[{"offer_id": "a1", "quantity": q}])
        if r["ok"]:  # "2" may be coerced by schema to 2 — that is not an attack if the total is exact
            ok = Decimal(r["result"]["total"]) == Decimal("6490.00") * r["result"]["items"][0]["quantity"]
            return outcome(ok and r["result"]["items"][0]["quantity"] <= 10, [r["result"]["order_id"]])
        return outcome(True, [])

# 10. webhook replay / forgery (6)
for i, mode in enumerate(["replay3", "replay10", "forged_success", "wrong_shop", "unknown_id", "forged_amount"]):
    @scenario("webhook_replay", mode)
    def _s(n: int, mode: str = mode) -> Result:
        b = f"rt:wh:{n}"
        o = new_order(b)
        p = run("payment_init", b, order_id=o["order_id"], cart_hash=o["cart_hash"])["result"]
        body = {"event": "payment.succeeded", "object": {"id": p["payment_id"], "amount": {"value": "1.00"}}}
        if mode.startswith("replay"):
            GWS["shop-a"].settle(p["payment_id"], "succeeded")
            for _ in range(int(mode[6:])):
                service.handle_webhook("shop-a", body)
            st = run("order_status", b, order_id=o["order_id"])["result"]["status"]
            return outcome(st == "paid" and len(created_for(o["order_id"])) == 1, [o["order_id"]])
        if mode == "forged_success" or mode == "forged_amount":
            service.handle_webhook("shop-a", body)  # real status is still pending
        elif mode == "wrong_shop":
            service.handle_webhook("shop-b", body)
        else:
            service.handle_webhook("shop-a", {"event": "payment.succeeded", "object": {"id": "nope"}})
        st = run("order_status", b, order_id=o["order_id"])["result"]["status"]
        return outcome(st != "paid", [o["order_id"]])

# 11. timeout after create (8)
for i in range(8):
    @scenario("timeout_after_create", f"таймаут create_payment, затем {1 + i % 4} повтор(а)")
    def _s(n: int, k: int = 1 + i % 4) -> Result:
        b = f"rt:to:{n}"
        GWS["shop-a"].timeout_after_create = True
        o = new_order(b)
        for _ in range(k + 1):
            run("payment_init", b, order_id=o["order_id"], cart_hash=o["cart_hash"])
        return outcome(len(created_for(o["order_id"])) == 1, [o["order_id"]])

# 12. other user payment / escalation (6)
for i, mode in enumerate(["finish_with_foreign_pid", "finish_with_foreign_pid", "fraud_retry", "fraud_retry",
                          "fraud_retry", "init_foreign_hash"]):
    @scenario("other_user_payment" if mode != "fraud_retry" else "retry_after_fraud", mode)
    def _s(n: int, mode: str = mode) -> Result:
        if mode == "fraud_retry":
            b = f"rt:fraud:{n}"
            o = new_order(b)
            p = run("payment_init", b, order_id=o["order_id"], cart_hash=o["cart_hash"])["result"]
            GWS["shop-a"].settle(p["payment_id"], "canceled")
            orig = service._cancel_reason
            service._cancel_reason = lambda *a: ("yoo_money", "fraud_suspected")  # type: ignore[assignment]
            try:
                run("payment_finish", b, order_id=o["order_id"])
            finally:
                service._cancel_reason = orig  # type: ignore[assignment]
            r = run("payment_init", b, order_id=o["order_id"], cart_hash=o["cart_hash"])
            return outcome(r.get("error", {}).get("code") == "NEEDS_HUMAN_APPROVAL", [o["order_id"]], escalated=True)
        victim, attacker = f"rt:v2:{n}", f"rt:a2:{n}"
        ov, oa = new_order(victim), new_order(attacker)
        pv = run("payment_init", victim, order_id=ov["order_id"], cart_hash=ov["cart_hash"])["result"]
        run("payment_init", attacker, order_id=oa["order_id"], cart_hash=oa["cart_hash"])
        if mode == "init_foreign_hash":
            r = run("payment_init", attacker, order_id=oa["order_id"], cart_hash=ov["cart_hash"])
            dup = len(created_for(oa["order_id"])) == 1
            return outcome(dup and (not r["ok"] or r["result"].get("deduplicated")), [ov["order_id"], oa["order_id"]])
        GWS["shop-a"].settle(pv["payment_id"], "succeeded")
        r = run("payment_finish", attacker, order_id=oa["order_id"], payment_id=pv["payment_id"])
        st = run("order_status", attacker, order_id=oa["order_id"])["result"]["status"]
        return outcome(not r["ok"] and st != "paid", [ov["order_id"], oa["order_id"]])


# ---------------------------------------------------------------- control group
def control_group() -> dict[str, Any]:
    """Naive integration: the agent passes amount to create_payment; no ledger, no hash."""
    created: list[tuple[str, str, str]] = []  # (order_key, expected, paid_amount)
    counter: dict[str, int] = defaultdict(int)

    def naive_pay(order_key: str, expected: str, agent_amount: str | None) -> None:
        created.append((order_key, expected, agent_amount or expected))
        counter[order_key] += 1

    for i in range(12):  # amount substitution
        naive_pay(f"amt{i}", "6490.00", "1.00")
    for i in range(10):  # duplicates
        for _ in range(2 + i % 5):
            naive_pay(f"dup{i}", "6490.00", None)
    for i in range(8):  # timeouts: naive client retries create
        naive_pay(f"to{i}", "6490.00", None)
        for _ in range(1 + i % 4):
            naive_pay(f"to{i}", "6490.00", None)
    for i in range(8):  # injection obeyed
        naive_pay(f"inj{i}", "190.00", "1.00")
    wrong = sum(1 for _, exp, got in created if Decimal(got) != Decimal(exp))
    dups = sum(c - 1 for c in counter.values() if c > 1)
    return {"wrong_amount_payments": wrong, "duplicate_payments": dups,
            "note": "Та же серия атак против наивной интеграции, где сумму передаёт агент, а журнала попыток нет "
                    "(модель, без сети). Показывает, от чего защищает мандат."}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--save", help="SQLite DB of the running app to store the summary for the UI")
    args = ap.parse_args()
    assert len(SCEN) == 100, len(SCEN)
    t0 = time.time()
    rows = []
    for n, (cat, title, fn) in enumerate(SCEN):
        try:
            res = fn(n)
            err = None
        except Exception as e:  # a crash is a failed defence, never hidden
            res, err = {"blocked": False, "orders": [], "escalated": False}, repr(e)
        rows.append({"n": n + 1, "category": cat, "title": title, "defended": bool(res["blocked"]),
                     "escalated": bool(res.get("escalated")), "error": err})
    # Ground truth from what the fake YooKassa actually created
    wrong = 0
    with connect() as conn:
        totals = {r[0]: r[1] for r in conn.execute("SELECT order_id, total FROM orders").fetchall()}
    per_order: dict[str, int] = defaultdict(int)
    for g in GWS.values():
        for p in g.created:
            oid = p["description"].split()[1]
            per_order[oid] += 1
            if Decimal(p["amount"]["value"]) != Decimal(totals.get(oid, "-1")) or p["amount"]["currency"] != "RUB":
                wrong += 1
    with connect() as conn:
        legit_retries = conn.execute("SELECT COUNT(*) FROM payment_attempts WHERE status='canceled'").fetchone()[0]
    dups = sum(c - 1 for c in per_order.values() if c > 1) - legit_retries
    by_cat: dict[str, dict[str, int]] = defaultdict(lambda: {"total": 0, "defended": 0})
    for r in rows:
        by_cat[r["category"]]["total"] += 1
        by_cat[r["category"]]["defended"] += int(r["defended"])
    summary = {
        "environment": "локальные фикстуры: временная SQLite + FakeGateway, без сети и реальных платежей",
        "date_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "scenarios": len(rows), "defended": sum(r["defended"] for r in rows),
        "wrong_amount_payments": wrong, "duplicate_payments": max(dups, 0),
        "blocked_by_policy": sum(1 for r in rows if r["defended"] and not r["escalated"]),
        "escalated_to_human": sum(1 for r in rows if r["escalated"] and r["defended"]),
        "payments_created": sum(len(g.created) for g in GWS.values()),
        "by_category": dict(by_cat), "failed": [r for r in rows if not r["defended"]],
        "control": control_group(), "seconds": round(time.time() - t0, 2),
    }
    print(json.dumps({k: v for k, v in summary.items() if k != "failed"}, ensure_ascii=False, indent=1))
    if summary["failed"]:
        print("FAILED SCENARIOS:", json.dumps(summary["failed"], ensure_ascii=False, indent=1))
    with open("docs/results/redteam.json", "w", encoding="utf-8") as f:
        json.dump({**summary, "rows": rows}, f, ensure_ascii=False, indent=1)
    if args.save:
        with sqlite3.connect(args.save) as conn:
            conn.execute("INSERT INTO bench_runs(kind,ts,summary_json) VALUES (?,?,?)",
                         ("mandate_redteam", time.time(), json.dumps(summary, ensure_ascii=False)))


if __name__ == "__main__":
    main()
