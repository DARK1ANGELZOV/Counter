"""Subscriptions of shops to Prilavok: plans, a free trial, invoices and payment.

Prilavok has no merchant account of its own yet, so subscription payments go through the clearly labelled
SIMULATOR (sim_payments, the same page as the demo shops): no money moves. BILLING_MODE says so in every answer,
and the cabinet shows it. When a real account appears, only `_create_payment` / `_payment_status` change.

Prices are set slightly below what comparable Russian AI-consultant services list on their own pages (Dec 2026):
2 490 ₽ for 1 000 answers, 5 000 ₽ for 1 500 dialogs + 5 ₽ per extra dialog, 19 900 ₽ for 3 000 dialogs.
"""
from __future__ import annotations

import secrets
import time
from decimal import Decimal
from typing import Any

from app.config import get_settings
from app.db import connect, now
from app.errors import NotFound, ValidationFailed

BILLING_MODE = "demo"
TRIAL_DAYS = 14
TRIAL_DIALOGS = 100
YEAR_DISCOUNT = Decimal("0.15")
EXTRA_DIALOG_RUB = 4

PLANS: dict[str, dict[str, Any]] = {
    "start": {"name": "Старт", "month": 1990, "dialogs": 800, "sites": 1,
              "features": ["ИИ-продавец на одном сайте", "Корзина и оплата через вашу ЮKassa", "Кабинет: заказы, возвраты, спрос",
                           "Оценка качества каталога", "Журнал по каждому заказу"]},
    "shop": {"name": "Магазин", "month": 4490, "dialogs": 2000, "sites": 2, "popular": True,
             "features": ["Всё из «Старта»", "До двух сайтов", "Каталог открыт внешним ИИ-агентам",
                          "Отчёт «что ищут и не находят»", "Импорт каталога из YML и CSV"]},
    "business": {"name": "Бизнес", "month": 16900, "dialogs": 6000, "sites": 5,
                 "features": ["Всё из «Магазина»", "До пяти сайтов и касс", "Отчёт A/B: продажи с помощником и без",
                              "Приоритетная поддержка", "Помощь с настройкой каталога"]},
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS subscriptions (
    shop_id TEXT PRIMARY KEY, plan TEXT, status TEXT NOT NULL, trial_until REAL, paid_until REAL,
    period TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS billing_invoices (
    id TEXT PRIMARY KEY, shop_id TEXT NOT NULL, plan TEXT NOT NULL, period TEXT NOT NULL, amount TEXT NOT NULL,
    payment_id TEXT, status TEXT NOT NULL, mode TEXT NOT NULL, created_at REAL NOT NULL, paid_at REAL);
"""


def price(plan: str, period: str) -> Decimal:
    if plan not in PLANS:
        raise ValidationFailed("Неизвестный тариф")
    if period not in ("month", "year"):
        raise ValidationFailed("Период: month или year")
    m = Decimal(PLANS[plan]["month"])
    return m if period == "month" else (m * 12 * (1 - YEAR_DISCOUNT)).quantize(Decimal("1"))


def plans_public() -> dict[str, Any]:
    return {"plans": [{"id": k, **v, "year": int(price(k, "year")), "year_per_month": int(price(k, "year") / 12)} for k, v in PLANS.items()],
            "trial": {"days": TRIAL_DAYS, "dialogs": TRIAL_DIALOGS}, "extra_dialog_rub": EXTRA_DIALOG_RUB,
            "year_discount_pct": int(YEAR_DISCOUNT * 100), "mode": BILLING_MODE}


def _row(shop_id: str) -> dict[str, Any]:
    with connect() as conn:
        conn.executescript(SCHEMA)
        r = conn.execute("SELECT * FROM subscriptions WHERE shop_id=?", (shop_id,)).fetchone()
        if r is None:
            if conn.execute("SELECT 1 FROM shops WHERE shop_id=?", (shop_id,)).fetchone() is None:
                raise NotFound("Магазин не найден")
            t = now()
            conn.execute("INSERT INTO subscriptions(shop_id,plan,status,trial_until,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                         (shop_id, None, "trial", t + TRIAL_DAYS * 86400, t, t))
            r = conn.execute("SELECT * FROM subscriptions WHERE shop_id=?", (shop_id,)).fetchone()
    return dict(r)


def _dialogs_this_month(shop_id: str) -> int:
    start = time.time() - 30 * 86400
    with connect() as conn:
        return int(conn.execute(
            "SELECT COUNT(*) FROM chat_sessions WHERE scope_shop=? AND created_at>=? AND buyer_id NOT LIKE 'bench:%' "
            "AND buyer_id NOT LIKE 'verify:%' AND buyer_id NOT LIKE 'rt:%' AND buyer_id NOT LIKE 'demo:%' "
            "AND (transcript_json <> '[]' OR session_id IN (SELECT session_id FROM events WHERE name IN ('search_performed','query_submitted') "
            "AND session_id IS NOT NULL))", (shop_id, start)).fetchone()[0])


def status(shop_id: str) -> dict[str, Any]:
    refresh(shop_id)
    s = _row(shop_id)
    t = now()
    if s["status"] == "active" and (s["paid_until"] or 0) < t:
        s["status"] = "expired"
    if s["status"] == "trial" and (s["trial_until"] or 0) < t:
        s["status"] = "trial_over"
    plan = PLANS.get(s["plan"] or "")
    limit = plan["dialogs"] if plan and s["status"] == "active" else TRIAL_DIALOGS
    with connect() as conn:
        inv = [dict(r) for r in conn.execute("SELECT id,plan,period,amount,status,mode,created_at,paid_at FROM billing_invoices "
                                             "WHERE shop_id=? ORDER BY created_at DESC LIMIT 12", (shop_id,))]
    label = {"trial": "Пробный период", "trial_over": "Пробный период закончился", "active": "Подписка активна",
             "expired": "Подписка закончилась", "pending": "Ждём оплату"}.get(s["status"], s["status"])
    return {"status": s["status"], "status_text": label, "plan": s["plan"], "plan_name": plan["name"] if plan else None,
            "period": s["period"], "trial_until": s["trial_until"], "paid_until": s["paid_until"],
            "dialogs_used": _dialogs_this_month(shop_id), "dialogs_limit": limit, "invoices": inv, "mode": BILLING_MODE,
            "mode_note": "Демо-оплата: у Прилавка пока нет своего боевого магазина ЮKassa, поэтому подписка оплачивается "
                         "в симуляторе и деньги не списываются."}


def _create_payment(shop_id: str, amount: Decimal, description: str) -> tuple[str, str]:
    pid = "bill-" + secrets.token_hex(8)
    with connect() as conn:
        conn.execute("INSERT INTO sim_payments VALUES (?,?,?,?,?,?,?,?)",
                     (pid, shop_id, f"{amount:.2f}", "RUB", description, "pending", None, now()))
    return pid, get_settings().public_base_url.rstrip("/") + f"/sim/checkout/{pid}"


def _payment_status(pid: str) -> str | None:
    with connect() as conn:
        r = conn.execute("SELECT status FROM sim_payments WHERE payment_id=?", (pid,)).fetchone()
    return r[0] if r else None


def checkout(shop_id: str, plan: str, period: str) -> dict[str, Any]:
    amount = price(plan, period)
    _row(shop_id)
    with connect() as conn:  # one open invoice at a time: a repeated click returns the same payment
        r = conn.execute("SELECT * FROM billing_invoices WHERE shop_id=? AND status='pending' AND plan=? AND period=?",
                         (shop_id, plan, period)).fetchone()
    if r:
        return {"invoice_id": r["id"], "amount": r["amount"], "confirmation_url": get_settings().public_base_url.rstrip("/") + f"/sim/checkout/{r['payment_id']}",
                "mode": BILLING_MODE, "reused": True}
    what = f"Подписка Прилавок «{PLANS[plan]['name']}» на {'1 месяц' if period == 'month' else '1 год'}"
    pid, url = _create_payment(shop_id, amount, what)
    iid = "inv-" + secrets.token_hex(6)
    with connect() as conn:
        conn.execute("INSERT INTO billing_invoices(id,shop_id,plan,period,amount,payment_id,status,mode,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                     (iid, shop_id, plan, period, f"{amount:.2f}", pid, "pending", BILLING_MODE, now()))
    from app.analytics.events import track
    track("subscription_checkout", shop_id=shop_id, plan=plan, period=period, amount=f"{amount:.2f}", mode=BILLING_MODE)
    return {"invoice_id": iid, "amount": f"{amount:.2f}", "confirmation_url": url, "mode": BILLING_MODE, "reused": False}


def refresh(shop_id: str) -> None:
    """Apply paid invoices: the period starts from now or extends the current one."""
    with connect() as conn:
        conn.executescript(SCHEMA)
        pend = [dict(r) for r in conn.execute("SELECT * FROM billing_invoices WHERE shop_id=? AND status='pending'", (shop_id,))]
    for inv in pend:
        st = _payment_status(inv["payment_id"])
        if st == "succeeded":
            days = 30 if inv["period"] == "month" else 365
            with connect() as conn:
                n = conn.execute("UPDATE billing_invoices SET status='paid', paid_at=? WHERE id=? AND status='pending'",
                                 (now(), inv["id"])).rowcount
                if n == 1:  # applied exactly once
                    cur = conn.execute("SELECT paid_until FROM subscriptions WHERE shop_id=?", (shop_id,)).fetchone()
                    base = max(now(), (cur[0] if cur and cur[0] else 0))
                    conn.execute("UPDATE subscriptions SET plan=?, period=?, status='active', paid_until=?, updated_at=? WHERE shop_id=?",
                                 (inv["plan"], inv["period"], base + days * 86400, now(), shop_id))
        elif st == "canceled":
            with connect() as conn:
                conn.execute("UPDATE billing_invoices SET status='canceled' WHERE id=? AND status='pending'", (inv["id"],))
