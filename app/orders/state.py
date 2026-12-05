"""Order state machine. Only payments/service.py moves an order to `paid`,
and only after a verified payment status from YooKassa (MCP or webhook re-check)."""
from __future__ import annotations

from app.errors import InvalidState

CREATED = "created"
PAYMENT_PENDING = "payment_pending"
PAID = "paid"
PAYMENT_FAILED = "payment_failed"
PRICE_CHANGED = "price_changed"
CANCELLED = "cancelled"
ON_HOLD = "on_hold"  # escalated to a human (e.g. fraud_suspected)
PARTIALLY_REFUNDED = "partially_refunded"
REFUNDED = "refunded"

TRANSITIONS: dict[str, set[str]] = {
    CREATED: {PAYMENT_PENDING, PRICE_CHANGED, CANCELLED},
    PAYMENT_PENDING: {PAID, PAYMENT_FAILED, ON_HOLD},
    PAYMENT_FAILED: {PAYMENT_PENDING, PRICE_CHANGED, CANCELLED, ON_HOLD},
    ON_HOLD: {PAYMENT_PENDING, CANCELLED},
    PRICE_CHANGED: {CANCELLED},
    PAID: {PARTIALLY_REFUNDED, REFUNDED},
    PARTIALLY_REFUNDED: {REFUNDED},
    REFUNDED: set(),
    CANCELLED: set(),
}

LABELS = {
    CREATED: "создан, ждёт оплаты", PAYMENT_PENDING: "ссылка на оплату выдана",
    PAID: "оплачен (статус подтверждён платёжным шлюзом магазина)", PAYMENT_FAILED: "оплата не прошла",
    PRICE_CHANGED: "цена изменилась — нужен новый заказ", CANCELLED: "отменён",
    ON_HOLD: "передан человеку на проверку",
    PARTIALLY_REFUNDED: "оплачен, часть возвращена", REFUNDED: "деньги возвращены полностью",
}


def check(current: str, new: str) -> None:
    if new not in TRANSITIONS.get(current, set()):
        raise InvalidState(f"Переход заказа {current} → {new} запрещён", current=current, requested=new)
