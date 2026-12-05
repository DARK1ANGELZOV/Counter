"""Receipt data (54-ФЗ) for YooKassa, built from the frozen order — never from the AI.

The hackathon test shop runs in «receipt check» mode: every create_payment must carry a `receipt`
(scenario «Платёж и чек одновременно»). Positions are the order lines at their fixed prices plus
delivery as a service; the receipt total must equal the payment amount exactly, otherwise the
payment is not created.
"""
from __future__ import annotations

import json
import re
from decimal import Decimal
from typing import Any

from app.errors import MandateViolation, ValidationFailed
from app.orders.mandate import money

_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")

DEFAULT = {"enabled": False, "tax_system_code": 1, "vat_code": 1}  # 1 = ОСН; vat_code 1 = без НДС


def settings(shop: dict[str, Any]) -> dict[str, Any]:
    return DEFAULT | json.loads(shop.get("receipt_json") or "{}")


def normalize_contact(raw: str | None) -> dict[str, str] | None:
    """Buyer's e-mail or phone for the receipt → {"email": ...} or {"phone": "79001234567"}; None if empty."""
    s = (raw or "").strip()
    if not s:
        return None
    if "@" in s:
        if not _EMAIL.match(s) or len(s) > 254:
            raise ValidationFailed("Почта для чека указана с ошибкой")
        return {"email": s}
    digits = re.sub(r"\D", "", s)
    if len(digits) == 11 and digits[0] in "78":
        return {"phone": "7" + digits[1:]}
    if len(digits) == 10 and digits[0] == "9":
        return {"phone": "7" + digits}
    raise ValidationFailed("Телефон для чека: 11 цифр, например +7 900 123-45-67")


def mask_contact(c: dict[str, str] | None) -> str | None:
    if not c:
        return None
    if "email" in c:
        name, _, domain = c["email"].partition("@")
        return f"{name[:1]}***@{domain}"
    return f"+{c['phone'][:2]}***{c['phone'][-2:]}"


def build_refund(order: dict[str, Any], shop: dict[str, Any], lines: list[dict[str, Any]],
                 delivery: str | None) -> dict[str, Any] | None:
    """Refund receipt: exactly the returned lines (+ delivery for a full return)."""
    cfg = settings(shop)
    if not cfg["enabled"]:
        return None
    contact = json.loads(order.get("contact_json") or "null")
    if not contact:
        raise ValidationFailed("У заказа нет контакта покупателя для чека возврата")
    items = [{"description": ln["name"][:128], "amount": {"value": f"{money(ln['unit_price'])}", "currency": "RUB"},
              "vat_code": cfg["vat_code"], "quantity": int(ln["quantity"]), "measure": "piece",
              "payment_subject": "commodity", "payment_mode": "full_payment"} for ln in lines]
    if delivery and money(delivery) > 0:
        items.append({"description": "Доставка", "amount": {"value": f"{money(delivery)}", "currency": "RUB"},
                      "vat_code": cfg["vat_code"], "quantity": 1, "measure": "piece",
                      "payment_subject": "service", "payment_mode": "full_payment"})
    return {"customer": contact, "items": items, "internet": True, "tax_system_code": cfg["tax_system_code"]}


def build(order: dict[str, Any], shop: dict[str, Any]) -> dict[str, Any] | None:
    """The `receipt` object for create_payment, or None if the shop does not send receipts."""
    cfg = settings(shop)
    if not cfg["enabled"]:
        return None
    contact = json.loads(order.get("contact_json") or "null")
    if not contact:
        raise ValidationFailed("Для чека нужна почта или телефон покупателя: оформите заказ заново с контактом")
    items = []
    for it in json.loads(order["items_json"]):
        items.append({"description": it["name"][:128], "amount": {"value": f"{money(it['unit_price'])}", "currency": "RUB"},
                      "vat_code": cfg["vat_code"], "quantity": int(it["quantity"]), "measure": "piece",
                      "payment_subject": "commodity", "payment_mode": "full_payment"})
    delivery = money(order.get("delivery_cost") or "0")
    if delivery > 0:
        items.append({"description": "Доставка", "amount": {"value": f"{delivery}", "currency": "RUB"},
                      "vat_code": cfg["vat_code"], "quantity": 1, "measure": "piece",
                      "payment_subject": "service", "payment_mode": "full_payment"})
    total = sum((Decimal(i["amount"]["value"]) * i["quantity"] for i in items), Decimal("0"))
    if money(total) != money(order["total"]):
        raise MandateViolation(f"Сумма чека {total} не равна сумме заказа {order['total']}: платёж не создаётся")
    return {"customer": contact, "items": items, "internet": True, "tax_system_code": cfg["tax_system_code"]}
