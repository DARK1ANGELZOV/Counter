"""payment_init / payment_finish / reconcile / webhook — the money path.

Guarantees (covered by tests and bench/mandate_redteam.py):
* amount = f(stored order) only; the caller cannot pass an amount;
* at most one active attempt per order (DB partial unique index);
* a create_payment timeout never leads to a blind second create: the attempt
  becomes `unknown` and is reconciled through get_payments_list by trace token;
* an order becomes `paid` only after get_payment confirms `succeeded` with the
  exact amount, currency and trace token of OUR attempt, via THIS shop's token.
"""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
from typing import Any

from app.audit import logger as audit
from app.catalog.search import get_offer
from app.config import get_settings
from app.db import connect, dumps, now, transaction
from app.errors import (
    InvalidState,
    MandateViolation,
    NeedsHumanApproval,
    NotFound,
    OutOfStock,
    PaymentStateUnknown,
    PriceChanged,
    PrilavokError,
    UpstreamError,
    UpstreamTimeout,
    ValidationFailed,
)
from app.merchants.registry import gateway_for
from app.orders import mandate, state
from app.orders.checkout import _event, load_order, order_view

ACTIVE = ("creating", "pending", "unknown")
HOLD_REASONS = {"fraud_suspected", "country_forbidden"}


def _iso(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _set_status(conn: sqlite3.Connection, order: dict[str, Any], new: str, hold: str | None = None) -> None:
    state.check(order["status"], new)
    conn.execute("UPDATE orders SET status=?, hold_reason=?, updated_at=? WHERE order_id=?",
                 (new, hold, now(), order["order_id"]))
    _event(conn, order["order_id"], f"status:{new}", {"from": order["status"], "hold": hold})
    order["status"] = new
    _pending_events.append((new, dict(order), hold))


_pending_events: list[tuple[str, dict[str, Any], str | None]] = []


def flush_events() -> None:
    """Emit analytics for status transitions after the DB transaction is closed."""
    from app.analytics import events as ev
    while _pending_events:
        new, o, hold = _pending_events.pop(0)
        if o["buyer_id"].startswith(("verify:", "bench:", "rt:")):
            continue
        from app import tg
        tg.order_event(new, o)
        common = {"buyer_id": o["buyer_id"], "channel": o.get("channel"), "shop_id": o["shop_id"],
                  "order_id": o["order_id"]}
        if new == state.PAID:
            with connect() as conn:
                attempts = conn.execute("SELECT COUNT(*) FROM payment_attempts WHERE order_id=?",
                                        (o["order_id"],)).fetchone()[0]
            ev.track("payment_succeeded", **common, total=o["total"], attempts=attempts,
                     s_since_session_start=ev.seconds_since_session_start(ev.session_of(o["buyer_id"])))
        elif new == state.PAYMENT_FAILED:
            ev.track("payment_failed", **common)
        elif new == state.ON_HOLD:
            ev.track("order_on_hold", **common, reason=hold)
        elif new == state.PRICE_CHANGED:
            ev.track("price_changed", **common)


def _policy(status: str, tool: str, order: dict[str, Any], buyer_id: str | None, detail: Any) -> None:
    audit.log(kind="policy", source="local", status=status, shop_id=order["shop_id"], actor=buyer_id,
              tool=tool, args={"order_id": order["order_id"]}, result=detail)


def verify_mandate(order: dict[str, Any], provided_hash: str, buyer_id: str | None) -> None:
    items = json.loads(order["items_json"])
    ful = json.loads(order.get("fulfillment_json") or "{}")
    delivery_cost = mandate.money(order.get("delivery_cost") or "0")
    total = mandate.money(mandate.compute_total(items) + delivery_cost)
    expected = mandate.cart_hash(order_id=order["order_id"], shop_id=order["shop_id"], buyer_id=order["buyer_id"],
                                 items=items, total=total, currency=order["currency"],
                                 fulfillment_type=ful.get("type", "pickup"), delivery_cost=delivery_cost)
    if expected != order["cart_hash"] or f"{total}" != order["total"]:
        _policy("blocked", "mandate", order, buyer_id, {"reason": "stored order tampered"})
        raise MandateViolation("Целостность заказа нарушена — оплата заблокирована")
    if (provided_hash or "").strip().lower() != expected:
        _policy("blocked", "mandate", order, buyer_id, {"reason": "cart_hash mismatch"})
        raise MandateViolation("cart_hash не совпадает с оформленным заказом — состав или сумма изменены")
    if order["currency"] not in mandate.ALLOWED_CURRENCIES:
        raise MandateViolation("Недопустимая валюта заказа")


def actualize_order(order: dict[str, Any]) -> list[dict[str, Any]]:
    """Re-check every line against the current catalog. Returns list of changes."""
    changes = []
    for it in json.loads(order["items_json"]):
        cur = get_offer(order["shop_id"], it["offer_id"])
        if cur is None:
            changes.append({"offer_id": it["offer_id"], "change": "removed"})
        elif cur["available"] == 0:
            changes.append({"offer_id": it["offer_id"], "change": "out_of_stock"})
        elif mandate.money(cur["price"]) != mandate.money(it["unit_price"]):
            changes.append({"offer_id": it["offer_id"], "change": "price",
                            "old": it["unit_price"], "new": cur["price"]})
    return changes


SAVE_CONSENT = ("Покупатель согласился сохранить способ оплаты в ЮKassa магазина для оплаты следующих заказов "
                "в этом магазине в одно нажатие. Каждое списание подтверждается покупателем отдельно; сохранённый "
                "способ можно забыть в любой момент.")
INVOICE_DAYS = 3


def payment_init(order_id: str, cart_hash: str, buyer_id: str | None, method: str = "link", save_card: bool = False,
                 saved_id: int | None = None, payment_method: str | None = None) -> dict[str, Any]:
    """method: link — payment page; invoice — invoice page valid INVOICE_DAYS days; saved — one-click with a saved card.
    save_card / saved_id are set ONLY by an explicit action of the buyer in the UI (not available to AI agents)."""
    if method not in ("link", "invoice", "saved"):
        raise ValidationFailed("Способ оплаты: link, invoice или saved")
    order = load_order(order_id, buyer_id)
    if order["status"] == state.PAID:
        raise InvalidState("Заказ уже оплачен")
    if order["status"] == state.ON_HOLD:
        raise NeedsHumanApproval("Заказ на проверке у сотрудника магазина: повторная оплата без одобрения запрещена",
                                 hold_reason=order.get("hold_reason"))
    if order["status"] not in (state.CREATED, state.PAYMENT_FAILED, state.PAYMENT_PENDING):
        raise InvalidState(f"Оплата недоступна в статусе {order['status']}")
    verify_mandate(order, cart_hash, buyer_id)
    if method != "link" and getattr(gateway_for(order["shop_id"]), "source", "") == "simulator":
        raise ValidationFailed("Счёт и оплата сохранённой картой доступны только в магазинах, подключённых к ЮKassa")

    # Existing active attempt? Never create a second one.
    with connect() as conn:
        active = conn.execute("SELECT * FROM payment_attempts WHERE order_id=? AND status IN (?,?,?)",
                              (order_id, *ACTIVE)).fetchone()
    if active is not None:
        active = dict(active)
        if active["status"] == "unknown":
            reconcile_attempt(active)
            return payment_init(order_id, cart_hash, buyer_id, method, save_card, saved_id) if _attempt(active["attempt_id"])["status"] != "unknown" \
                else _raise_unknown(order)
        if active["status"] == "pending":
            payment_finish(order_id, None, buyer_id)  # maybe it was paid/cancelled meanwhile
            att = _attempt(active["attempt_id"])
            if att["status"] == "pending" and (att.get("kind") or "link") != method and method != "link":
                raise InvalidState("По заказу уже выдана ссылка на оплату другого вида: дождитесь её или оплатите по ней",
                                   active_kind=att.get("kind") or "link", confirmation_url=att["confirmation_url"])
            if att["status"] == "pending":
                _ensure_pending(order_id)
                _policy("deduplicated", "payment_init", order, buyer_id, {"payment_id": att["payment_id"]})
                return {"deduplicated": True, "payment_id": att["payment_id"], "kind": att.get("kind") or "link",
                        "confirmation_url": att["confirmation_url"], "amount": att["amount"],
                        "currency": att["currency"], "order": order_view(order_id, None),
                        "note": "Активная ссылка уже существует — новый платёж не создан"}
            if att["status"] == "succeeded":
                return {"already_paid": True, "order": order_view(order_id, None)}
            order = load_order(order_id, buyer_id)
            if order["status"] == state.ON_HOLD:
                raise NeedsHumanApproval("Заказ передан сотруднику магазина", hold_reason=order.get("hold_reason"))
        else:  # creating: another request is in flight
            raise PaymentStateUnknown("Платёж уже создаётся — повторите проверку через несколько секунд")

    changes = actualize_order(order)
    if changes:
        with transaction() as conn:
            if order["status"] != state.PRICE_CHANGED:
                _set_status(conn, order, state.PRICE_CHANGED)
        _policy("blocked", "actualize", order, buyer_id, {"changes": changes})
        if any(c["change"] == "out_of_stock" for c in changes):
            raise OutOfStock("Товар закончился. Нужен новый заказ с согласия покупателя", changes=changes)
        raise PriceChanged("Цена или состав изменились. Нужен новый checkout с согласия покупателя", changes=changes)

    amount = order["total"]
    currency = order["currency"]
    with transaction() as conn:
        n = conn.execute("SELECT COALESCE(MAX(attempt_no),0)+1 FROM payment_attempts WHERE order_id=?",
                         (order_id,)).fetchone()[0]
        desc = mandate.payment_description(order_id, n, order["cart_hash"])
        token = mandate.trace_token(order_id, n, order["cart_hash"])
        try:
            cur = conn.execute(
                "INSERT INTO payment_attempts(order_id,shop_id,attempt_no,status,amount,currency,description,"
                "trace_token,created_at,updated_at,kind,save_method) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (order_id, order["shop_id"], n, "creating", amount, currency, desc, token, now(), now(), method,
                 "required" if save_card and method == "link" else None))
        except sqlite3.IntegrityError as e:
            raise PaymentStateUnknown("Параллельная попытка оплаты уже создаётся") from e
        attempt_id = int(cur.lastrowid or 0)
    _policy("allowed", "mandate", order, buyer_id, {"amount": amount, "currency": currency, "attempt": n})

    gw = gateway_for(order["shop_id"])  # ONLY this shop's credentials
    from app.merchants.registry import get_shop
    from app.orders import receipt as rcpt
    args: dict[str, Any] = {"amount": {"value": amount, "currency": currency}, "description": desc}
    try:
        rec = rcpt.build(order, get_shop(order["shop_id"]))
        if method == "saved":
            args["payment_method_id"] = _saved_method(saved_id, order, buyer_id)
        elif save_card:
            args["save_payment_method"] = "required"
    except PrilavokError:
        _update_attempt(attempt_id, status="failed_to_create")
        raise
    if rec:
        args["receipt"] = rec
    # the buyer's choice (SberPay, T-Pay, СБП…) is passed only where the gateway can honour it (REST API); with MCP the
    # method is chosen on the YooKassa page itself
    from app.payments.api_gateway import YooKassaAPIGateway
    if payment_method and method == "link" and isinstance(gw, YooKassaAPIGateway):
        if payment_method not in registry_methods(order["shop_id"]):
            _update_attempt(attempt_id, status="failed_to_create")
            raise ValidationFailed("Этот способ оплаты магазин не принимает")
        args["payment_method"] = payment_method
    if method == "invoice":
        return _create_invoice(order, attempt_id, n, args, gw, buyer_id)
    try:
        res = gw.call("create_payment", args)
    except UpstreamTimeout:
        _update_attempt(attempt_id, status="unknown")
        add = _attempt(attempt_id)
        reconcile_attempt(add)
        if _attempt(attempt_id)["status"] == "unknown":
            _raise_unknown(order)
        return payment_init(order_id, cart_hash, buyer_id)
    except UpstreamError:
        _update_attempt(attempt_id, status="failed_to_create")
        raise
    pid = str(res.get("id") or "")
    url = res.get("confirmation_url") or (res.get("confirmation") or {}).get("confirmation_url")
    got = res.get("amount") or {}
    if not pid or (not url and method != "saved"):  # a saved-card payment needs no payment page
        _update_attempt(attempt_id, status="failed_to_create")
        raise UpstreamError("ЮKassa не вернула id или ссылку на оплату", upstream=res)
    if mandate.money(got.get("value", "0")) != mandate.money(amount) or got.get("currency") != currency:
        _update_attempt(attempt_id, status="mismatch", payment_id=pid)
        _policy("alert", "amount_check", order, buyer_id, {"expected": amount, "got": got})
        raise MandateViolation("Сумма созданного платежа не совпала с мандатом — ссылка не выдаётся")
    _update_attempt(attempt_id, status="pending", payment_id=pid, confirmation_url=url)
    _ensure_pending(order_id)
    add_note(order_id, "payment_created", {"payment_id": pid, "attempt": n, "source": gw.source, "kind": method})
    if method == "saved":  # charged without a page: verify the result right away
        payment_finish(order_id, pid, buyer_id)
    return {"payment_id": pid, "confirmation_url": url, "amount": amount, "currency": currency, "kind": method,
            "attempt_no": n, "source": gw.source, "order": order_view(order_id, None)}


def _saved_method(saved_id: int | None, order: dict[str, Any], buyer_id: str | None) -> str:
    """A saved card can be used only by its owner, only in the shop where it was saved, only if not revoked."""
    if saved_id is None or buyer_id is None:
        raise ValidationFailed("Не выбран сохранённый способ оплаты")
    with connect() as conn:
        r = conn.execute("SELECT * FROM saved_methods WHERE id=? AND buyer_id=? AND shop_id=? AND revoked_at IS NULL",
                         (saved_id, buyer_id, order["shop_id"])).fetchone()
    if r is None:
        raise NotFound("Сохранённый способ оплаты не найден для этого магазина")
    return str(r["payment_method_id"])


def _create_invoice(order: dict[str, Any], attempt_id: int, n: int, args: dict[str, Any], gw: Any,
                    buyer_id: str | None) -> dict[str, Any]:
    """Invoice (create_invoice): the payer gets a page with the order lines and pays within INVOICE_DAYS days.
    Useful to pay later or to forward to an accountant. Amount and lines come from the frozen order."""
    import datetime as _dt
    items = json.loads(order["items_json"])
    cart = [{"description": it["name"][:128], "price": {"value": f"{mandate.money(it['unit_price'])}", "currency": "RUB"},
             "quantity": int(it["quantity"])} for it in items]
    delivery = mandate.money(order.get("delivery_cost") or "0")
    if delivery > 0:
        cart.append({"description": "Доставка", "price": {"value": f"{delivery}", "currency": "RUB"}, "quantity": 1})
    expires = (_dt.datetime.now(_dt.UTC) + _dt.timedelta(days=INVOICE_DAYS)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    inv_args = {"amount": args["amount"], "description": args["description"], "cart": cart, "expires_at": expires}
    if "receipt" in args:
        inv_args["receipt"] = args["receipt"]
    try:
        res = gw.call("create_invoice", inv_args)
    except UpstreamTimeout:
        _update_attempt(attempt_id, status="unknown")
        raise PaymentStateUnknown("ЮKassa не ответила: проверьте счёт позже, второй счёт не создаём") from None
    except UpstreamError:
        _update_attempt(attempt_id, status="failed_to_create")
        raise
    got = res.get("amount") or {}
    if not res.get("id") or not res.get("url"):
        _update_attempt(attempt_id, status="failed_to_create")
        raise UpstreamError("ЮKassa не вернула счёт", upstream=res)
    if mandate.money(got.get("value", "0")) != mandate.money(args["amount"]["value"]):
        _update_attempt(attempt_id, status="mismatch")
        raise MandateViolation("Сумма счёта не совпала с мандатом — ссылка не выдаётся")
    with connect() as conn:
        conn.execute("UPDATE payment_attempts SET status='pending', invoice_id=?, confirmation_url=?, updated_at=? "
                     "WHERE attempt_id=?", (res["id"], res["url"], now(), attempt_id))
    _ensure_pending(order["order_id"])
    add_note(order["order_id"], "invoice_created", {"invoice_id": res["id"], "attempt": n, "expires_at": expires})
    return {"invoice_id": res["id"], "confirmation_url": res["url"], "expires_at": res.get("expires_at", expires),
            "amount": args["amount"]["value"], "currency": "RUB", "kind": "invoice", "attempt_no": n, "source": gw.source,
            "order": order_view(order["order_id"], None)}


def _sync_invoice(att: dict[str, Any], gw: Any) -> dict[str, Any]:
    """Invoice attempt: link the payment created by the payer (get_invoice → payment_details)."""
    inv = gw.call("get_invoice", {"id": att["invoice_id"]})
    pd = inv.get("payment_details") or {}
    if mandate.money((inv.get("amount") or {}).get("value", "0")) != mandate.money(att["amount"]):
        raise MandateViolation("Сумма счёта в ЮKassa не совпадает с мандатом")
    if pd.get("id") and not att.get("payment_id"):
        _update_attempt(att["attempt_id"], payment_id=pd["id"])
        att["payment_id"] = pd["id"]
    if inv.get("status") == "canceled" and not pd.get("id"):
        _update_attempt(att["attempt_id"], status="canceled", cancel_reason="invoice_expired_or_canceled")
        with transaction() as conn:
            o = load_order(att["order_id"], None)
            if o["status"] == state.PAYMENT_PENDING:
                _set_status(conn, o, state.PAYMENT_FAILED)
    return inv


def remember_method(order: dict[str, Any], att: dict[str, Any], payment: dict[str, Any]) -> None:
    pm = payment.get("payment_method_id")
    if not pm or att.get("save_method") != "required" or order["buyer_id"].startswith(("verify:", "rt:")):
        return
    with connect() as conn:
        conn.execute("INSERT OR IGNORE INTO saved_methods(buyer_id,shop_id,payment_method_id,title,source_order,consent_text,"
                     "created_at) VALUES (?,?,?,?,?,?,?)", (order["buyer_id"], order["shop_id"], pm,
                     f"Карта из заказа {order['order_id']}", order["order_id"], SAVE_CONSENT, now()))
    audit.log(kind="saved_method", source="local", status="saved", shop_id=order["shop_id"], actor=order["buyer_id"],
              tool="save_payment_method", args={"order_id": order["order_id"]}, result={"saved": True})


def saved_methods(buyer_id: str, shop_id: str | None = None) -> list[dict[str, Any]]:
    q, p = "SELECT id, shop_id, title, created_at FROM saved_methods WHERE buyer_id=? AND revoked_at IS NULL", [buyer_id]
    if shop_id:
        q += " AND shop_id=?"
        p.append(shop_id)
    with connect() as conn:
        return [dict(r) for r in conn.execute(q + " ORDER BY id DESC", p).fetchall()]


def forget_method(buyer_id: str, saved_id: int) -> bool:
    with connect() as conn:
        n = conn.execute("UPDATE saved_methods SET revoked_at=? WHERE id=? AND buyer_id=? AND revoked_at IS NULL",
                         (now(), saved_id, buyer_id)).rowcount
    return n == 1


def _ensure_pending(order_id: str) -> None:
    with transaction() as conn:
        o = load_order(order_id, None)
        if o["status"] in (state.CREATED, state.PAYMENT_FAILED):
            _set_status(conn, o, state.PAYMENT_PENDING)


def _raise_unknown(order: dict[str, Any]) -> dict[str, Any]:
    raise PaymentStateUnknown("Связь с ЮKassa прервалась после запроса на создание платежа. "
                              "Новый платёж НЕ создаётся, пока не выяснится судьба предыдущего.")


def _attempt(attempt_id: int) -> dict[str, Any]:
    with connect() as conn:
        return dict(conn.execute("SELECT * FROM payment_attempts WHERE attempt_id=?", (attempt_id,)).fetchone())


def _update_attempt(attempt_id: int, **fields: Any) -> None:
    fields["updated_at"] = now()
    cols = ", ".join(f"{k}=?" for k in fields)
    with transaction() as conn:
        conn.execute(f"UPDATE payment_attempts SET {cols} WHERE attempt_id=?", (*fields.values(), attempt_id))


def reconcile_attempt(attempt: dict[str, Any]) -> None:
    """Find a payment created before a timeout by its trace token. Never creates anything."""
    gw = gateway_for(attempt["shop_id"])
    try:
        res = gw.call("get_payments_list", {"created_at_gte": _iso(attempt["created_at"] - 120), "limit": 100})
    except UpstreamError:
        return
    for p in res.get("items", []) or []:
        if attempt["trace_token"] in str(p.get("description", "")):
            url = p.get("confirmation_url") or (p.get("confirmation") or {}).get("confirmation_url")
            st = p.get("status")
            # Mark as pending first; payment_finish then applies the verified final status.
            _update_attempt(attempt["attempt_id"], status="pending", payment_id=p.get("id"), confirmation_url=url)
            _ensure_pending(attempt["order_id"])
            add_note(attempt["order_id"], "reconciled", {"payment_id": p.get("id"), "status": st})
            if st != "pending":
                payment_finish(attempt["order_id"], None, None)
            return
    if now() - attempt["created_at"] > get_settings().pending_unknown_grace_s:
        _update_attempt(attempt["attempt_id"], status="failed_to_create")
        add_note(attempt["order_id"], "reconcile_gave_up", {"attempt": attempt["attempt_no"]})


def add_note(order_id: str, event: str, data: Any) -> None:
    with connect() as conn:
        _event(conn, order_id, event, data)


def order_receipt(order_id: str, buyer_id: str | None) -> dict[str, Any]:
    """Fiscal receipt of a paid order, read from YooKassa (get_receipts). Read-only."""
    order = load_order(order_id, buyer_id)
    with connect() as conn:
        att = conn.execute("SELECT payment_id FROM payment_attempts WHERE order_id=? AND status='succeeded' "
                           "ORDER BY attempt_no DESC LIMIT 1", (order_id,)).fetchone()
    if att is None:
        return {"order_id": order_id, "receipts": [], "note": "Заказ ещё не оплачен: чека нет"}
    gw = gateway_for(order["shop_id"])
    if gw.source == "simulator":
        return {"order_id": order_id, "receipts": [], "note": "Симулятор оплаты: настоящих чеков нет"}
    res = gw.call("get_receipts", {"payment_id": att["payment_id"]})
    keep = ("id", "type", "status", "fiscal_document_number", "fiscal_storage_number", "fiscal_attribute", "registered_at")
    items = [{k: r.get(k) for k in keep if r.get(k) is not None} for r in res.get("items", [])]
    return {"order_id": order_id, "payment_id": att["payment_id"], "receipts": items,
            "note": "Тестовый магазин: ЮKassa имитирует онлайн-кассу, в ОФД чек не уходит"}


def payment_finish(order_id: str, payment_id: str | None, buyer_id: str | None) -> dict[str, Any]:
    order = load_order(order_id, buyer_id)
    with connect() as conn:
        inv = conn.execute("SELECT * FROM payment_attempts WHERE order_id=? AND kind='invoice' AND status='pending' "
                           "AND payment_id IS NULL ORDER BY attempt_no DESC LIMIT 1", (order_id,)).fetchone()
    if inv is not None:
        _sync_invoice(dict(inv), gateway_for(order["shop_id"]))
        order = load_order(order_id, buyer_id)
    with connect() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM payment_attempts WHERE order_id=? AND payment_id IS NOT NULL ORDER BY attempt_no DESC",
            (order_id,)).fetchall()]
    if payment_id:
        rows = [r for r in rows if r["payment_id"] == payment_id]
        if not rows:
            _policy("blocked", "payment_finish", order, buyer_id, {"reason": "foreign payment_id"})
            raise MandateViolation("Этот платёж не относится к заказу")
    if not rows:
        return {"order": order_view(order_id, None), "payment": None, "note": "Платёж ещё не создавался"}
    att = rows[0]
    if order["status"] == state.PAID or att["status"] in ("succeeded", "canceled", "mismatch"):
        return {"order": order_view(order_id, None), "payment": {"id": att["payment_id"], "status": att["status"]}}
    gw = gateway_for(order["shop_id"])
    p = gw.call("get_payment", {"id": att["payment_id"]})
    st = p.get("status")
    got = p.get("amount") or {}
    if st == "succeeded":
        # Our own payments carry the trace token in the description; a payment created by the payer on an
        # invoice page is tied to the order through get_invoice (payment_details) instead.
        token_ok = (att.get("kind") == "invoice") or att["trace_token"] in str(p.get("description", att["trace_token"]))
        ok = (mandate.money(got.get("value", "0")) == mandate.money(att["amount"])
              and got.get("currency") == att["currency"] and token_ok)
        if not ok:
            _update_attempt(att["attempt_id"], status="mismatch")
            _policy("alert", "payment_finish", order, buyer_id, {"expected": att["amount"], "got": got})
            raise MandateViolation("Оплаченный платёж не совпадает с мандатом — заказ НЕ отмечен оплаченным")
        _update_attempt(att["attempt_id"], status="succeeded")
        with transaction() as conn:
            o = load_order(order_id, None)
            if o["status"] != state.PAID:
                _set_status(conn, o, state.PAID)
        remember_method(order, att, p)
    elif st == "canceled":
        party, reason = _cancel_reason(order["shop_id"], att["payment_id"], gw.source)
        _update_attempt(att["attempt_id"], status="canceled", cancel_party=party, cancel_reason=reason)
        with transaction() as conn:
            o = load_order(order_id, None)
            if reason in HOLD_REASONS:
                _set_status(conn, o, state.ON_HOLD, hold=reason)
            elif o["status"] == state.PAYMENT_PENDING:
                _set_status(conn, o, state.PAYMENT_FAILED)
    return {"order": order_view(order_id, None), "payment": {"id": att["payment_id"], "status": st,
                                                               "source": gw.source}}


def _cancel_reason(shop_id: str, payment_id: str, source: str) -> tuple[str | None, str]:
    """MCP does not return cancellation_details. Sources, in order:
    simulator record; optional read-only REST API; otherwise `unknown`."""
    if source == "simulator":
        from app.payments.gateway import sim_cancel_reason
        r = sim_cancel_reason(payment_id) or "unknown"
        return ("yoo_money" if r in ("country_forbidden",) else "payment_network"), r
    from app.merchants.registry import api_credentials
    creds = api_credentials(shop_id)
    if creds:
        from app.payments.gateway import fetch_cancellation_via_api
        d = fetch_cancellation_via_api(creds[0], creds[1], payment_id)
        if d:
            return d.get("party"), d.get("reason") or "unknown"
    return None, "unknown"


def handle_webhook(shop_id: str, body: dict[str, Any], ip: str | None = None) -> dict[str, Any]:
    """Webhook body is NOT trusted: we only take the object id and re-check it via the shop's MCP
    (get_payment / get_refund / get_invoice). Events: payment.succeeded, payment.canceled,
    payment.waiting_for_capture, refund.succeeded."""
    obj = body.get("object") or {}
    pid = str(obj.get("id") or "")
    event = str(body.get("event") or "")
    if not pid:
        return {"ignored": "no object id"}
    with connect() as conn:
        try:
            conn.execute("INSERT INTO webhook_events(dedupe_key, shop_id, received_at, event, ip) VALUES (?,?,?,?,?)",
                         (f"{event}:{pid}", shop_id, now(), event, ip))
            first = True
        except sqlite3.IntegrityError:
            first = False
    if event.startswith("refund."):
        return _refund_webhook(shop_id, pid, event, first)
    with connect() as conn:
        att = conn.execute("SELECT * FROM payment_attempts WHERE payment_id=? AND shop_id=?",
                           (pid, shop_id)).fetchone()
    if att is None:  # maybe the payer paid an invoice: link it through get_invoice
        with connect() as conn:
            invs = [dict(r) for r in conn.execute(
                "SELECT * FROM payment_attempts WHERE shop_id=? AND kind='invoice' AND status='pending' AND payment_id IS NULL "
                "ORDER BY attempt_id DESC LIMIT 20", (shop_id,)).fetchall()]
        gw = gateway_for(shop_id)
        for inv in invs:
            if (_sync_invoice(inv, gw).get("payment_details") or {}).get("id") == pid:
                with connect() as conn:
                    att = conn.execute("SELECT * FROM payment_attempts WHERE payment_id=? AND shop_id=?",
                                       (pid, shop_id)).fetchone()
                break
    if att is None:
        audit.log(kind="webhook", source="real", status="ignored", shop_id=shop_id, tool=event, args={"id": pid})
        return {"ignored": "unknown payment for this shop"}
    audit.log(kind="webhook", source="real", status="ok" if first else "duplicate", shop_id=shop_id,
              tool=event, args={"id": pid})
    res = payment_finish(att["order_id"], pid, None)
    flush_events()
    return {"order_status": res["order"]["status"], "duplicate": not first}


def _refund_webhook(shop_id: str, refund_id: str, event: str, first: bool) -> dict[str, Any]:
    from app.payments import refunds
    with connect() as conn:
        r = conn.execute("SELECT id FROM refunds WHERE refund_id=? AND shop_id=?", (refund_id, shop_id)).fetchone()
    if r is None:
        audit.log(kind="webhook", source="real", status="ignored", shop_id=shop_id, tool=event, args={"id": refund_id})
        return {"ignored": "unknown refund for this shop"}
    audit.log(kind="webhook", source="real", status="ok" if first else "duplicate", shop_id=shop_id, tool=event,
              args={"id": refund_id})
    res = refunds.refresh(int(r[0]))
    flush_events()
    return {"refund_status": res["status"], "duplicate": not first}


def webhook_stats(shop_id: str) -> dict[str, Any]:
    with connect() as conn:
        r = conn.execute("SELECT COUNT(*), MAX(received_at) FROM webhook_events WHERE shop_id=? AND ip IS NOT NULL AND ip<>'simulator'",
                         (shop_id,)).fetchone()
        last = conn.execute("SELECT event, received_at, ip FROM webhook_events WHERE shop_id=? AND ip IS NOT NULL "
                            "AND ip<>'simulator' ORDER BY received_at DESC LIMIT 1", (shop_id,)).fetchone()
    return {"count": r[0], "last_ts": r[1], "last_event": last[0] if last else None, "last_ip": last[2] if last else None}


def release_hold(order_id: str, operator: str) -> dict[str, Any]:
    """Human decision: allow a new payment attempt for an order on hold."""
    with transaction() as conn:
        o = load_order(order_id, None)
        if o["status"] != state.ON_HOLD:
            raise InvalidState("Заказ не на удержании")
        conn.execute("UPDATE orders SET status=?, hold_reason=NULL, updated_at=? WHERE order_id=?",
                     (state.PAYMENT_FAILED, now(), order_id))
        _event(conn, order_id, "hold_released", {"operator": operator})
    audit.log(kind="policy", source="local", status="approved", shop_id=o["shop_id"], actor=operator,
              tool="release_hold", args={"order_id": order_id})
    return order_view(order_id, None)


def cancel_order(order_id: str, buyer_id: str | None) -> dict[str, Any]:
    with transaction() as conn:
        o = load_order(order_id, buyer_id)
        _set_status(conn, o, state.CANCELLED)
    return order_view(order_id, None)


def list_orders(limit: int = 50) -> list[dict[str, Any]]:
    with connect() as conn:
        ids = [r[0] for r in conn.execute("SELECT order_id FROM orders ORDER BY created_at DESC LIMIT ?",
                                          (limit,)).fetchall()]
    return [order_view(i, None) for i in ids]


__all__ = ["payment_init", "payment_finish", "handle_webhook", "release_hold", "cancel_order",
           "list_orders", "NotFound", "dumps"]


def registry_methods(shop_id: str) -> list[str]:
    from app.merchants.registry import get_shop, payment_methods
    return payment_methods(get_shop(shop_id))
