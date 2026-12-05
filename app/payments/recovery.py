"""ДоОплата — payment recovery module.

The agent cannot overturn a bank decision. It explains the available reason,
offers only safe next steps, and creates a new attempt only after the previous
one is final and only for the same, unchanged order.
"""
from __future__ import annotations

from typing import Any

from app.orders.checkout import order_view
from app.payments.service import payment_finish

# Reasons as documented by YooKassa (cancellation_details.reason).
REASONS: dict[str, dict[str, Any]] = {
    "insufficient_funds": {"text": "На карте недостаточно средств.",
                           "next": ["pay_other_card", "pay_yoomoney_wallet", "pay_later"]},
    "card_expired": {"text": "Срок действия карты истёк.", "next": ["pay_other_card", "pay_yoomoney_wallet"]},
    "3d_secure_failed": {"text": "Не пройдено подтверждение 3-D Secure (код из SMS/приложения банка).",
                         "next": ["retry_same_card", "pay_other_card"]},
    "call_issuer": {"text": "Банк-эмитент отклонил операцию без пояснений — нужно связаться с банком.",
                    "next": ["contact_bank", "pay_other_card"]},
    "general_decline": {"text": "Банк отклонил операцию без указания причины.",
                        "next": ["pay_other_card", "contact_bank"]},
    "invalid_card_number": {"text": "Неверный номер карты.", "next": ["retry_check_details"]},
    "invalid_csc": {"text": "Неверный CVC/CVV-код.", "next": ["retry_check_details"]},
    "issuer_unavailable": {"text": "Банк временно недоступен.", "next": ["retry_later", "pay_other_card"]},
    "payment_method_limit_exceeded": {"text": "Превышен лимит по способу оплаты.",
                                      "next": ["pay_other_card", "pay_yoomoney_wallet"]},
    "payment_method_restricted": {"text": "Операции по этому способу оплаты запрещены.",
                                  "next": ["pay_other_card", "contact_bank"]},
    "expired_on_confirmation": {"text": "Время на оплату истекло — покупатель не завершил оплату.",
                                "next": ["retry_same_card"]},
    "canceled_by_merchant": {"text": "Платёж отменён магазином.", "next": ["contact_shop"]},
    "fraud_suspected": {"text": "Платёж заблокирован из-за подозрения в мошенничестве.",
                        "next": ["human_review"], "hold": True},
    "country_forbidden": {"text": "Оплата картой банка этой страны запрещена.", "next": ["human_review"], "hold": True},
    "unknown": {"text": "ЮKassa не сообщила причину через MCP (поле cancellation_details в MCP недоступно).",
                "next": ["retry_same_card", "pay_other_card", "contact_shop"]},
}

NEXT_TEXT = {
    "pay_other_card": "Оплатить другой картой (новая ссылка, та же сумма)",
    "pay_yoomoney_wallet": "Оплатить кошельком ЮMoney на странице оплаты",
    "pay_later": "Оплатить позже по новой ссылке",
    "retry_same_card": "Повторить оплату (новая ссылка)",
    "retry_check_details": "Повторить, внимательно проверив данные карты",
    "retry_later": "Повторить через несколько минут",
    "contact_bank": "Связаться с банком, выпустившим карту",
    "contact_shop": "Связаться с магазином",
    "human_review": "Передано сотруднику магазина: агент сам повторять не будет",
}


def explain_failure(order_id: str, buyer_id: str | None) -> dict[str, Any]:
    payment_finish(order_id, None, buyer_id)  # refresh the fact first
    order = order_view(order_id, None)
    attempts = order["payment_attempts"]
    last = attempts[-1] if attempts else None
    if not last or last["status"] not in ("canceled",):
        return {"order": order, "failed": False,
                "message": "Последняя попытка не отменена — восстанавливать нечего"}
    reason = last.get("cancel_reason") or "unknown"
    info = REASONS.get(reason, REASONS["unknown"])
    return {
        "order_id": order_id, "failed": True, "reason_code": reason, "party": last.get("cancel_party"),
        "explanation": info["text"], "needs_human": bool(info.get("hold")),
        "safe_next_steps": [{"code": c, "text": NEXT_TEXT[c]} for c in info["next"]],
        "rules": ["Сумма и состав заказа не меняются без нового согласия покупателя",
                  "Новая попытка создаётся только через payment_init с тем же cart_hash",
                  "Агент не может отменить решение банка и не гарантирует успех"],
        "order_status": order["status"],
    }
