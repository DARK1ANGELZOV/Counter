"""Поручения: «купи, когда цена станет ≤ X» — the agent works on its own, money moves only inside a signed mandate.

Two kinds:
- notify (the AI agent may create it): when a matching offer is in stock at ≤ max_price, the server fixes an order
  (checkout) and tells the buyer «цена упала, заказ готов — оплатить?». No money moves without the buyer.
- auto (only the buyer, in the UI, with a saved card): the buyer signs a mandate in advance — this exact product,
  this shop, at most max_total ₽, this card, until expires_at, once. When the price comes, the server buys:
  checkout → the order total is checked against max_total → create_payment with payment_method_id.
  The AI agent can neither create nor widen such a mandate.

Checks run every WATCH_INTERVAL_S, after every catalog import and right after a poручение is created.
"""
from __future__ import annotations

import time
from decimal import Decimal
from typing import Any

from app.audit import logger as audit
from app.catalog import search as catalog
from app.config import get_settings
from app.db import connect, now
from app.errors import NotFound, PrilavokError, ValidationFailed

WATCH_INTERVAL_S = 300
ACTIVE = ("active",)
STATUS_TEXT = {
    "active": "слежу за ценой",
    "firing": "цена подошла — оформляю заказ",
    "ready": "цена подошла — заказ готов, ждёт вашей оплаты",
    "bought": "куплено автоматически по вашему поручению",
    "needs_action": "цена подошла, но нужна ваша помощь",
    "expired": "срок поручения истёк",
    "cancelled": "отменено",
}


def _row(r: Any) -> dict[str, Any]:
    d = dict(r)
    d["status_text"] = STATUS_TEXT.get(d["status"], d["status"])
    d["auto"] = d.get("auto_saved_id") is not None
    if d.get("offer_id"):
        o = catalog.get_offer(d["shop_id"], d["offer_id"])
        d["name"] = o["name"] if o else None
        d["current_price"] = str(o["price"]) if o else None
    return d


def create(buyer_id: str, *, max_price: Decimal, quantity: int = 1, query: str | None = None, shop_id: str | None = None,
           offer_id: str | None = None, contact: str | None = None, auto_saved_id: int | None = None, days: int = 7,
           created_by: str = "buyer") -> dict[str, Any]:
    s = get_settings()
    if max_price <= 0 or max_price * quantity > s.max_order_total_rub:
        raise ValidationFailed(f"Цена поручения должна быть больше 0 и не выше лимита заказа {s.max_order_total_rub} ₽")
    if not 1 <= quantity <= s.max_qty_per_line:
        raise ValidationFailed("Количество от 1 до 10")
    if not offer_id and not (query and len(query.strip()) >= 3):
        raise ValidationFailed("Укажите товар: offer_id или запрос")
    if offer_id and not shop_id:
        raise ValidationFailed("Для конкретного товара нужен shop_id")
    if auto_saved_id is not None:
        if created_by != "buyer":
            raise ValidationFailed("Автопокупку может поручить только покупатель сам, ИИ-агент — нет")
        if not offer_id:
            raise ValidationFailed("Автопокупка — только для конкретного товара, не для запроса: иначе можно купить не то")
        with connect() as conn:
            card = conn.execute("SELECT shop_id FROM saved_methods WHERE id=? AND buyer_id=? AND revoked_at IS NULL",
                                (auto_saved_id, buyer_id)).fetchone()
        if card is None or card["shop_id"] != shop_id:
            raise NotFound("Сохранённая карта этого магазина не найдена")
    if offer_id and catalog.get_offer(shop_id or "", offer_id) is None:
        raise NotFound("Товар не найден в этом магазине")
    max_total = (max_price * quantity).quantize(Decimal("0.01"))
    with connect() as conn:
        n = conn.execute("SELECT COUNT(*) FROM watches WHERE buyer_id=? AND status='active'", (buyer_id,)).fetchone()[0]
        if n >= 10:
            raise ValidationFailed("Не больше 10 активных поручений")
        cur = conn.execute(
            "INSERT INTO watches(buyer_id,query,shop_id,offer_id,max_price,quantity,max_total,contact,auto_saved_id,status,"
            "created_by,created_at,expires_at,checks) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,0)",
            (buyer_id, (query or "").strip()[:200] or None, shop_id, offer_id, f"{max_price:.2f}", quantity, f"{max_total}",
             contact, auto_saved_id, "active", created_by, now(), now() + days * 86400))
        wid = int(cur.lastrowid or 0)
    audit.log(kind="watch", source=created_by, status="created", tool="watch_create",
              args={"watch_id": wid, "max_total": f"{max_total}", "auto": auto_saved_id is not None}, result={}, duration_ms=0)
    check(wid)  # the price may already be right
    return get(buyer_id, wid)


def get(buyer_id: str, wid: int) -> dict[str, Any]:
    with connect() as conn:
        r = conn.execute("SELECT * FROM watches WHERE id=? AND buyer_id=?", (wid, buyer_id)).fetchone()
    if r is None:
        raise NotFound("Поручение не найдено")
    return _row(r)


def list_for(buyer_id: str) -> list[dict[str, Any]]:
    with connect() as conn:
        return [_row(r) for r in conn.execute("SELECT * FROM watches WHERE buyer_id=? ORDER BY id DESC LIMIT 30", (buyer_id,))]


def cancel(buyer_id: str, wid: int) -> dict[str, Any]:
    with connect() as conn:
        n = conn.execute("UPDATE watches SET status='cancelled', updated_at=? WHERE id=? AND buyer_id=? AND status='active'",
                         (now(), wid, buyer_id)).rowcount
    if n != 1:
        raise NotFound("Активное поручение не найдено")
    return get(buyer_id, wid)


def _set(wid: int, **kw: Any) -> None:
    kw["updated_at"] = now()
    cols = ", ".join(f"{k}=?" for k in kw)
    with connect() as conn:
        conn.execute(f"UPDATE watches SET {cols} WHERE id=?", (*kw.values(), wid))  # noqa: S608 — column names are ours


def _candidate(w: dict[str, Any]) -> dict[str, Any] | None:
    limit = Decimal(w["max_price"])
    if w["offer_id"]:
        o = catalog.get_offer(w["shop_id"], w["offer_id"])
        if o and int(o.get("available") or 0) and Decimal(str(o["price"])) <= limit:
            return {"shop_id": w["shop_id"], "offer_id": w["offer_id"], "name": o["name"], "price": str(o["price"])}
        return None
    hits = catalog.search(w["query"], shop_id=w["shop_id"], max_price=float(limit), in_stock_only=True, limit=10)
    if not hits:
        return None
    h = min(hits[:5], key=lambda x: Decimal(str(x["price"])))  # among the most relevant, the cheapest
    return {"shop_id": h["shop_id"], "offer_id": h["offer_id"], "name": h["name"], "price": str(h["price"])}


def check(wid: int) -> dict[str, Any] | None:
    """One check of one active поручение. Returns the new state if it fired (and tells the buyer in Telegram)."""
    w = _check(wid)
    if w:
        from app import tg
        tg.watch_event(w)
    return w


def _check(wid: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM watches WHERE id=? AND status='active'", (wid,)).fetchone()
    if r is None:
        return None
    w = dict(r)
    if w["expires_at"] < now():
        _set(wid, status="expired")
        return None
    _set(wid, checks=w["checks"] + 1, last_check_at=now())
    c = _candidate(w)
    if not c:
        return None
    # Claim the поручение atomically: only the one who moves it active → firing goes on to order and pay.
    # Two concurrent checks (the worker tick and a manual run) must never create two orders or charge twice.
    with connect() as conn:
        claimed = conn.execute("UPDATE watches SET status='firing', updated_at=? WHERE id=? AND status='active'",
                               (now(), wid)).rowcount
    if claimed != 1:
        return None
    try:
        return _fire(wid, w, c)
    except Exception as e:  # unexpected: hand over to the buyer, never retry automatically (a retry could pay twice)
        _set(wid, status="needs_action", note=f"Цена подошла ({c['price']} ₽), но исполнить поручение не удалось; "
                                              "проверьте заказы и оплатите вручную")
        audit.log(kind="watch", source="server", status="error", tool="watch_fire", args={"watch_id": wid},
                  result={"error": type(e).__name__}, duration_ms=0)
        raise


def _fire(wid: int, w: dict[str, Any], c: dict[str, Any]) -> dict[str, Any] | None:
    from app.orders import checkout as orders
    from app.payments import service
    try:
        order = orders.checkout(buyer_id=w["buyer_id"], shop_id=c["shop_id"],
                                items=[{"offer_id": c["offer_id"], "quantity": w["quantity"]}], fulfillment="pickup",
                                address=None, channel="watch", contact=w["contact"])
    except PrilavokError as e:
        _set(wid, status="needs_action", note=f"Цена подошла ({c['price']} ₽), но заказ не оформлен: {e.message}")
        return get(w["buyer_id"], wid)
    total = Decimal(order["total"])
    if total > Decimal(w["max_total"]):  # e.g. pickup is not free in this shop: never exceed the signed amount
        _set(wid, status="needs_action", order_id=order["order_id"],
             note=f"Итог {total} ₽ с получением больше лимита поручения {w['max_total']} ₽ — нужна ваша оплата вручную")
        return get(w["buyer_id"], wid)
    if w["auto_saved_id"] is None:
        _set(wid, status="ready", order_id=order["order_id"], triggered_at=now(),
             note=f"«{c['name']}» за {c['price']} ₽ — заказ {order['order_id']} на {total} ₽ готов к оплате")
        return get(w["buyer_id"], wid)
    try:
        pay = service.payment_init(order["order_id"], order["cart_hash"], w["buyer_id"], method="saved",
                                   saved_id=w["auto_saved_id"])
        st = pay.get("order", {}).get("status")
    except PrilavokError as e:
        _set(wid, status="needs_action", order_id=order["order_id"], note=f"Заказ готов, автосписание не прошло: {e.message}")
        return get(w["buyer_id"], wid)
    _set(wid, status="bought" if st == "paid" else "ready", order_id=order["order_id"], triggered_at=now(),
         note=f"«{c['name']}» куплен за {total} ₽ (лимит {w['max_total']} ₽), платёж {pay.get('payment_id')}"
         if st == "paid" else f"Заказ {order['order_id']} создан, платёж ещё обрабатывается")
    audit.log(kind="watch", source="server", status="auto_paid" if st == "paid" else "auto_pending", tool="watch_fire",
              args={"watch_id": wid, "order_id": order["order_id"], "total": f"{total}", "max_total": w["max_total"]},
              result={}, duration_ms=0)
    return get(w["buyer_id"], wid)


def check_all() -> dict[str, int]:
    with connect() as conn:
        ids = [r[0] for r in conn.execute("SELECT id FROM watches WHERE status='active' ORDER BY id")]
    fired = 0
    for wid in ids:
        try:
            if check(wid):
                fired += 1
        except Exception as e:  # noqa: BLE001 — one broken поручение must not stop the others
            audit.log(kind="watch", source="server", status="error", tool="watch_check", args={"watch_id": wid},
                      result={"error": str(e)[:200]}, duration_ms=0)
    return {"checked": len(ids), "fired": fired, "at": int(time.time())}
