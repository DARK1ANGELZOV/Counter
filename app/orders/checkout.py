"""Checkout: freezes cart composition and server-side prices into an order."""
from __future__ import annotations

import json
import secrets
from typing import Any

from app.audit import logger as audit
from app.catalog.search import AVAILABILITY_TEXT, get_offer
from app.config import get_settings
from app.db import connect, dumps, now, transaction
from app.errors import NotFound, OutOfStock, PolicyBlocked, ValidationFailed
from app.merchants.registry import get_shop
from app.orders import mandate, state


def _event(conn: Any, order_id: str, event: str, data: Any = None) -> None:
    conn.execute("INSERT INTO order_events(order_id,ts,event,data_json) VALUES (?,?,?,?)",
                 (order_id, now(), event, dumps(data) if data is not None else None))


def add_event(order_id: str, event: str, data: Any = None) -> None:
    with connect() as conn:
        _event(conn, order_id, event, data)


def checkout(*, buyer_id: str, shop_id: str, items: list[dict[str, Any]], fulfillment: str = "pickup",
             address: str | None = None, channel: str | None = None, contact: str | None = None) -> dict[str, Any]:
    s = get_settings()
    shop = get_shop(shop_id)
    if shop["status"] != "active":
        raise PolicyBlocked("Магазин не активен")
    if not items:
        raise ValidationFailed("Корзина пуста")
    if len(items) > 20:
        raise ValidationFailed("Слишком много позиций (максимум 20)")
    if fulfillment not in ("pickup", "delivery"):
        raise ValidationFailed("Способ получения: pickup или delivery")
    if fulfillment == "delivery" and not (address or "").strip():
        raise ValidationFailed("Для доставки нужен адрес")
    from app.orders import receipt
    buyer_contact = receipt.normalize_contact(contact)
    if receipt.settings(shop)["enabled"] and not buyer_contact:
        raise ValidationFailed("Магазин отправляет чек (54-ФЗ): нужна почта или телефон покупателя",
                               need="contact")
    merged: dict[str, int] = {}
    for it in items:
        oid = str(it.get("offer_id", "")).strip()
        qty = it.get("quantity", 1)
        if not oid or not isinstance(qty, int) or isinstance(qty, bool):
            raise ValidationFailed("Каждая позиция: offer_id (строка) и quantity (целое)")
        if qty < 1 or qty > s.max_qty_per_line:
            raise PolicyBlocked(f"Количество должно быть от 1 до {s.max_qty_per_line}")
        merged[oid] = merged.get(oid, 0) + qty
    frozen: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    for oid, qty in merged.items():
        offer = get_offer(shop_id, oid)  # scoped to THIS shop: foreign offers are not found
        if offer is None:
            raise NotFound(f"Товар {oid} не найден в магазине {shop_id}")
        if offer["available"] == 0:
            raise OutOfStock(f"«{offer['name']}» нет в наличии по данным фида")
        if offer["currency"] not in mandate.ALLOWED_CURRENCIES:
            raise PolicyBlocked(f"Валюта {offer['currency']} не поддерживается")
        rows.append(offer)
        frozen.append({"offer_id": oid, "name": offer["name"], "quantity": qty,
                       "unit_price": offer["price"], "currency": offer["currency"],
                       "old_unit_price": offer.get("oldprice"),
                       "availability": AVAILABILITY_TEXT.get(offer["available"], AVAILABILITY_TEXT[None])})
    subtotal = mandate.compute_total(frozen)
    quote = mandate.fulfillment_quote(rows)
    terms = quote[fulfillment]
    if not terms.get("available"):
        raise PolicyBlocked(f"Способ получения недоступен: {terms.get('note')}")
    delivery_cost = mandate.money(terms["cost"])
    total = mandate.money(subtotal + delivery_cost)
    if total > s.max_order_total_rub:
        raise PolicyBlocked(f"Сумма заказа {total} ₽ выше лимита {s.max_order_total_rub} ₽")
    order_id = "PR-" + secrets.token_hex(4).upper()
    chash = mandate.cart_hash(order_id=order_id, shop_id=shop_id, buyer_id=buyer_id, items=frozen,
                              total=total, currency="RUB", fulfillment_type=fulfillment, delivery_cost=delivery_cost)
    pickup = json.loads(shop["pickup_json"] or "null")
    from app.analytics.events import session_of
    ful = {"type": fulfillment, "cost": f"{delivery_cost}", "days": terms.get("days"),
           "rules_from_feed": terms.get("rules_from_feed", False), "note": terms.get("note"),
           "pickup": pickup if fulfillment == "pickup" else None,
           "address": (address or "").strip()[:300] if fulfillment == "delivery" else None}
    with transaction() as conn:
        conn.execute(
            "INSERT INTO orders(order_id,shop_id,buyer_id,status,items_json,total,currency,cart_hash,"
            "fulfillment_json,created_at,updated_at,channel,subtotal,delivery_cost,session_id,contact_json)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (order_id, shop_id, buyer_id, state.CREATED, dumps(frozen), f"{total}", "RUB", chash,
             dumps(ful), now(), now(), channel, f"{subtotal}", f"{delivery_cost}", session_of(buyer_id),
             dumps(buyer_contact) if buyer_contact else None),
        )
        _event(conn, order_id, "checkout", {"items": len(frozen), "total": f"{total}", "cart_hash": chash})
    audit.log(kind="mandate", source="local", status="ok", shop_id=shop_id, actor=buyer_id, tool="checkout",
              args={"items": [{"offer_id": k, "quantity": v} for k, v in merged.items()]},
              result={"order_id": order_id, "total": f"{total}", "cart_hash": chash})
    return order_view(order_id, buyer_id)


def load_order(order_id: str, buyer_id: str | None) -> dict[str, Any]:
    """buyer_id=None means trusted internal/admin access."""
    with connect() as conn:
        r = conn.execute("SELECT * FROM orders WHERE order_id=?", (order_id,)).fetchone()
    if r is None or (buyer_id is not None and r["buyer_id"] != buyer_id):
        # Same answer for "missing" and "foreign" — no enumeration of other buyers' orders.
        raise NotFound(f"Заказ {order_id} не найден")
    return dict(r)


def order_view(order_id: str, buyer_id: str | None) -> dict[str, Any]:
    o = load_order(order_id, buyer_id)
    with connect() as conn:
        attempts = [dict(a) for a in conn.execute(
            "SELECT attempt_no,status,payment_id,amount,currency,confirmation_url,cancel_party,cancel_reason,kind "
            "FROM payment_attempts WHERE order_id=? ORDER BY attempt_no", (order_id,)).fetchall()]
        shop_row = conn.execute("SELECT name, CASE WHEN gateway='api' THEN 'yookassa_api' ELSE payment_mode END AS payment_mode "
                                "FROM shops WHERE shop_id=?", (o["shop_id"],)).fetchone()
        shop_name, payment_mode = shop_row[0], shop_row[1]
    return {
        "order_id": o["order_id"], "shop_id": o["shop_id"], "shop_name": shop_name,
        "payment_gateway": {"yookassa_mcp": "ЮKassa MCP", "yookassa_api": "ЮKassa API"}.get(payment_mode, "СИМУЛЯТОР (не ЮKassa)"),
        "status": o["status"], "status_text": state.LABELS.get(o["status"], o["status"]),
        "items": json.loads(o["items_json"]), "total": o["total"], "currency": o["currency"],
        "subtotal": o.get("subtotal") or o["total"], "delivery_cost": o.get("delivery_cost") or "0.00",
        "discount": _discount(json.loads(o["items_json"])), "channel": o.get("channel"),
        "cart_hash": o["cart_hash"], "fulfillment": json.loads(o["fulfillment_json"] or "null"),
        "hold_reason": o.get("hold_reason"), "payment_attempts": attempts,
        "receipt_to": _receipt_to(o),
    }


def _receipt_to(o: dict[str, Any]) -> str | None:
    from app.orders.receipt import mask_contact
    return mask_contact(json.loads(o.get("contact_json") or "null"))


def _discount(items: list[dict[str, Any]]) -> str:
    """Discount vs. the feed's oldprice (informational; the amount paid is the current price)."""
    from decimal import Decimal
    d = sum((Decimal(i["old_unit_price"]) - Decimal(i["unit_price"])) * int(i["quantity"])
            for i in items if i.get("old_unit_price"))
    return f"{Decimal(d).quantize(Decimal('0.01'))}"
