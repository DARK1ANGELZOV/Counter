"""Payment mandate: the amount is a pure function of server-stored order data.

The LLM never supplies an amount, price or currency. It can only reference an
order_id and echo the cart_hash it received from checkout. Any mismatch blocks
the payment.
"""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from typing import Any

ALLOWED_CURRENCIES = {"RUB"}


def money(value: str | Decimal) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"))


def compute_total(items: list[dict[str, Any]]) -> Decimal:
    return money(sum((money(i["unit_price"]) * int(i["quantity"]) for i in items), Decimal("0")))


def cart_hash(*, order_id: str, shop_id: str, buyer_id: str, items: list[dict[str, Any]],
              total: Decimal, currency: str, fulfillment_type: str = "pickup",
              delivery_cost: Decimal | str = "0") -> str:
    canon: dict[str, Any] = {
        "order_id": order_id, "shop_id": shop_id, "buyer_id": buyer_id, "currency": currency,
        "total": f"{money(total)}",
        "items": sorted(({"offer_id": i["offer_id"], "quantity": int(i["quantity"]),
                          "unit_price": f"{money(i['unit_price'])}"} for i in items),
                        key=lambda x: x["offer_id"]),
    }
    cost = money(delivery_cost)
    if fulfillment_type != "pickup" or cost != 0:
        canon["fulfillment"] = {"type": fulfillment_type, "cost": f"{cost}"}
    raw = json.dumps(canon, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def payment_description(order_id: str, attempt_no: int, chash: str) -> str:
    """<=128 chars (YooKassa limit). Trace token lets us find the payment after a timeout."""
    return f"Прилавок {order_id} #{attempt_no} {chash[:8]}"


def trace_token(order_id: str, attempt_no: int, chash: str) -> str:
    return f"{order_id} #{attempt_no} {chash[:8]}"


def fulfillment_quote(lines: list[dict[str, Any]]) -> dict[str, Any]:
    """Pickup / delivery terms for a set of offer rows, strictly from feed data.

    Conservative rule for multi-item orders: the order pays the highest of the
    applicable per-item cheapest costs. False = not available, None = no rules.
    """
    def per_item(key: str) -> list[Any]:
        out = []
        for row in lines:
            raw = row.get(f"{key}_json")
            out.append(json.loads(raw) if raw else None)
        return out

    result: dict[str, Any] = {}
    pickups = per_item("pickup")
    if all(p is not False for p in pickups):
        costs, days = [], []
        for p in pickups:
            if p:
                best = min(p, key=lambda o: money(o["cost"]))
                costs.append(money(best["cost"]))
                days.append(best.get("days"))
        result["pickup"] = {"available": True, "cost": f"{max(costs) if costs else Decimal('0.00')}",
                            "days": next((d for d in days if d), None),
                            "rules_from_feed": bool(costs),
                            "note": None if costs else "условия самовывоза подтверждает магазин"}
    else:
        result["pickup"] = {"available": False, "note": "самовывоз недоступен для части товаров"}
    deliveries = per_item("delivery")
    if deliveries and all(isinstance(d, list) and d for d in deliveries):
        bests = [min(d, key=lambda o: money(o["cost"])) for d in deliveries]
        worst = max(bests, key=lambda o: money(o["cost"]))
        result["delivery"] = {"available": True, "cost": f"{money(worst['cost'])}", "days": worst.get("days"),
                              "rules_from_feed": True}
    else:
        result["delivery"] = {"available": False,
                              "note": "в фиде магазина нет правил доставки для этих товаров"}
    return result
