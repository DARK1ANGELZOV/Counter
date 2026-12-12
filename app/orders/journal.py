"""Evidence journal of one order: who agreed to what, at which amount, in which order — for disputes and chargebacks.

Read-only. Built from the order's own records: the frozen cart and amount, every payment attempt, every status change,
the reconciliation notes, refunds. The last block is a set of CHECKS computed from those records: the amount of every
payment attempt equals the amount frozen at checkout, a paid order has exactly one successful attempt, a refund never
exceeds what was paid. A check that fails is shown as failed — the journal does not smooth anything over.
The buyer's chat and personal data are not part of it.
"""
from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from app.db import connect
from app.orders import state

_TEXT = {
    "checkout": "Покупатель подтвердил состав и сумму заказа: сервер зафиксировал цены из каталога магазина",
    "payment_created": "Создан платёж в кассе магазина",
    "reconciled": "После сбоя платёж найден в кассе магазина, повторно не создавался",
    "reconcile_gave_up": "Платёж так и не найден после таймаута — попытка закрыта",
    "hold_released": "Оператор снял заказ с проверки",
}


def _label(event: str) -> str:
    if event.startswith("status:"):
        new = event.split(":", 1)[1]
        return "Статус заказа: " + state.LABELS.get(new, new)
    return _TEXT.get(event, event[:80])


def _d(v: Any) -> Decimal | None:
    try:
        return Decimal(str(v))
    except Exception:  # noqa: BLE001 — a broken amount is itself a finding, handled by the caller
        return None


def build(order_id: str, buyer_id: str | None = None, shop_id: str | None = None) -> dict[str, Any]:
    """buyer_id: the buyer's own view; shop_id: the shop's view (only its own orders); neither: operator."""
    from app.orders.checkout import load_order
    o = load_order(order_id, buyer_id)
    if shop_id is not None and o["shop_id"] != shop_id:
        from app.errors import NotFound
        raise NotFound(f"Заказ {order_id} не найден")
    with connect() as conn:
        events = [dict(r) for r in conn.execute("SELECT ts, event, data_json FROM order_events WHERE order_id=? ORDER BY ts, id", (order_id,))]
        attempts = [dict(r) for r in conn.execute(
            "SELECT attempt_no, status, payment_id, amount, kind, created_at FROM payment_attempts WHERE order_id=? ORDER BY attempt_no", (order_id,))]
        refunds = [dict(r) for r in conn.execute("SELECT id, kind, amount, status, reason, created_at FROM refunds WHERE order_id=? ORDER BY id", (order_id,))]
    items = json.loads(o["items_json"])
    total = _d(o["total"])
    timeline: list[dict[str, Any]] = []
    for e in events:
        data = json.loads(e["data_json"] or "null") or {}
        extra = None
        if e["event"] == "checkout":
            extra = f"{data.get('items', len(items))} поз., итого {data.get('total', o['total'])} ₽; код мандата {str(data.get('cart_hash', ''))[:8]}…"
        elif e["event"] == "payment_created":
            extra = f"попытка {data.get('attempt')}, способ: {data.get('kind') or 'платёж'}"
        timeline.append({"ts": e["ts"], "event": e["event"], "text": _label(e["event"]), "detail": extra})
    for r in refunds:
        timeline.append({"ts": r["created_at"], "event": "refund", "text": f"Возврат ({r['kind']}) на {r['amount']} ₽: {r['status']}",
                         "detail": (r["reason"] or "")[:120] or None})
    timeline.sort(key=lambda x: x["ts"])

    ok_attempts = [a for a in attempts if a["status"] in ("succeeded", "paid")]
    paid_states = {state.PAID, state.PARTIALLY_REFUNDED, state.REFUNDED}
    refunded = sum((_d(r["amount"]) or Decimal(0) for r in refunds if r["status"] == "succeeded"), Decimal(0))
    checks = [
        {"check": "Сумма каждой попытки оплаты равна сумме, зафиксированной при оформлении",
         "ok": bool(attempts) is False or all(_d(a["amount"]) == total for a in attempts),
         "detail": ", ".join(f"№{a['attempt_no']}: {a['amount']}" for a in attempts) or "попыток оплаты нет"},
        {"check": "Оплаченный заказ имеет ровно одну успешную оплату",
         "ok": (len(ok_attempts) == 1) if o["status"] in paid_states else len(ok_attempts) == 0,
         "detail": f"успешных попыток: {len(ok_attempts)}, статус заказа: {o['status']}"},
        {"check": "Не больше одной активной попытки одновременно",
         "ok": sum(a["status"] in ("creating", "pending", "unknown") for a in attempts) <= 1,
         "detail": "активных: " + str(sum(a["status"] in ("creating", "pending", "unknown") for a in attempts))},
        {"check": "Возвращено не больше, чем оплачено",
         "ok": refunded <= (total or Decimal(0)),
         "detail": f"возвращено {refunded} из {o['total']}"},
    ]
    return {"order_id": order_id, "shop_id": o["shop_id"], "status": o["status"], "status_text": state.LABELS.get(o["status"], o["status"]),
            "total": o["total"], "currency": o["currency"], "created_at": o["created_at"],
            "items": [{"name": i["name"], "quantity": i["quantity"], "unit_price": i["unit_price"]} for i in items],
            "timeline": timeline, "checks": checks, "all_checks_ok": all(c["ok"] for c in checks),
            "note": "Журнал строится из записей самого заказа; чат покупателя и его личные данные сюда не входят."}
