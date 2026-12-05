"""Refunds (full and partial) through the shop's own YooKassa MCP connection (create_refund, hackathon server).

Money rules, enforced here and not by the AI:
 * the amount is computed from the frozen order lines (unit price × quantity being returned); delivery is
   returned only with a FULL return; nobody can pass an arbitrary amount;
 * a buyer (or the AI agent on their behalf) can only REQUEST a return; money moves only after a shop
   operator APPROVES it (human in the loop for an outgoing payment);
 * at most one refund per order is being created at a time (partial unique index), and before creating we
   re-read the refunds already made in YooKassa (get_refunds) so the total never exceeds the payment;
 * MCP has no idempotence key: on a timeout the refund becomes `unknown` and is reconciled through
   get_refunds by the trace token in its description — never created twice;
 * a refund is `succeeded` only when get_refund says so; the receipt (54-ФЗ) lists exactly the returned lines.
"""
from __future__ import annotations

import json
import secrets
import sqlite3
from decimal import Decimal
from typing import Any

from app.audit import logger as audit
from app.db import connect, dumps, now, transaction
from app.errors import (
    InvalidState,
    MandateViolation,
    NotFound,
    PrilavokError,
    UpstreamError,
    UpstreamTimeout,
    ValidationFailed,
)
from app.orders import state
from app.orders.checkout import load_order
from app.orders.mandate import money

ACTIVE = ("approved", "creating", "pending", "unknown")
OPEN = ("requested", *ACTIVE)
LABELS = {"requested": "ждёт решения магазина", "approved": "одобрен, создаётся", "creating": "создаётся в ЮKassa",
          "pending": "в обработке в ЮKassa", "unknown": "проверяем статус в ЮKassa", "succeeded": "деньги возвращены",
          "canceled": "ЮKassa отклонила возврат", "rejected": "магазин отказал", "failed": "не удалось создать"}


def _row(rid: int) -> dict[str, Any]:
    with connect() as conn:
        r = conn.execute("SELECT * FROM refunds WHERE id=?", (rid,)).fetchone()
    if r is None:
        raise NotFound("Возврат не найден")
    return dict(r)


def _update(rid: int, **f: Any) -> None:
    cols = ", ".join(f"{k}=?" for k in f)
    with connect() as conn:
        conn.execute(f"UPDATE refunds SET {cols}, updated_at=? WHERE id=?", (*f.values(), now(), rid))  # noqa: S608
        row = conn.execute("SELECT * FROM refunds WHERE id=?", (rid,)).fetchone()
    if f.get("status") in ("succeeded", "rejected", "canceled") and row is not None:
        from app import tg
        tg.refund_event(dict(row))


def _paid_attempt(order_id: str) -> dict[str, Any]:
    with connect() as conn:
        a = conn.execute("SELECT * FROM payment_attempts WHERE order_id=? AND status='succeeded' "
                         "ORDER BY attempt_no DESC LIMIT 1", (order_id,)).fetchone()
    if a is None:
        raise InvalidState("Заказ не оплачен: возвращать нечего")
    return dict(a)


def view(r: dict[str, Any]) -> dict[str, Any]:
    return {"id": r["id"], "order_id": r["order_id"], "kind": r["kind"], "amount": r["amount"],
            "lines": json.loads(r["lines_json"]), "delivery": r["delivery"], "reason": r["reason"],
            "status": r["status"], "status_text": LABELS.get(r["status"], r["status"]), "refund_id": r["refund_id"],
            "requested_by": "покупатель" if (r["requested_by"] or "").startswith(("web:", "mcp:", "bench:")) else r["requested_by"],
            "created_at": r["created_at"], "decided_by": r["decided_by"], "note": r["note"]}


def returned_so_far(order_id: str, exclude: int | None = None) -> tuple[dict[str, int], bool, Decimal]:
    """Quantities, delivery flag and amount already returned or being returned (all non-final-negative refunds)."""
    qty: dict[str, int] = {}
    delivery, amount = False, Decimal("0")
    with connect() as conn:
        rows = conn.execute("SELECT * FROM refunds WHERE order_id=? AND status IN ('requested','approved','creating',"
                            "'pending','unknown','succeeded') AND id IS NOT ?", (order_id, exclude)).fetchall()
    for r in rows:
        for ln in json.loads(r["lines_json"]):
            qty[ln["offer_id"]] = qty.get(ln["offer_id"], 0) + int(ln["quantity"])
        delivery = delivery or bool(r["delivery"])
        amount += money(r["amount"])
    return qty, delivery, amount


def _plan(order: dict[str, Any], items: list[dict[str, Any]] | None, exclude: int | None = None) -> dict[str, Any]:
    """Lines, amount and kind of a return. items=None → everything not yet returned (full return)."""
    bought = json.loads(order["items_json"])
    done_qty, done_delivery, _ = returned_so_far(order["order_id"], exclude)
    left = {it["offer_id"]: int(it["quantity"]) - done_qty.get(it["offer_id"], 0) for it in bought}
    want: dict[str, int] = {}
    if items is None:
        want = {k: v for k, v in left.items() if v > 0}
    else:
        for it in items:
            oid, q = str(it.get("offer_id", "")), it.get("quantity", 1)
            if not isinstance(q, int) or isinstance(q, bool) or q < 1:
                raise ValidationFailed("Количество к возврату — целое число от 1")
            if oid not in left:
                raise ValidationFailed(f"Товара {oid} нет в заказе")
            want[oid] = want.get(oid, 0) + q
        for oid, q in want.items():
            if q > left[oid]:
                raise ValidationFailed(f"Вернуть можно не больше {left[oid]} шт. товара {oid}")
    if not want:
        raise InvalidState("Все товары этого заказа уже возвращены или возвращаются")
    lines = [{"offer_id": it["offer_id"], "name": it["name"], "quantity": want[it["offer_id"]],
              "unit_price": f"{money(it['unit_price'])}"} for it in bought if want.get(it["offer_id"])]
    full = all(want.get(k, 0) == v for k, v in left.items() if v > 0) and sum(left.values()) == sum(want.values())
    delivery = money(order.get("delivery_cost") or "0")
    with_delivery = full and delivery > 0 and not done_delivery
    amount = sum((money(ln["unit_price"]) * ln["quantity"] for ln in lines), Decimal("0"))
    if with_delivery:
        amount += delivery
    everything = full and sum(done_qty.values()) == 0
    return {"lines": lines, "delivery": f"{delivery}" if with_delivery else None, "amount": money(amount),
            "kind": "full" if everything else "partial"}


def request(order_id: str, buyer_id: str | None, items: list[dict[str, Any]] | None, reason: str) -> dict[str, Any]:
    """Return request by the buyer (or by the operator when buyer_id is None). No money moves here."""
    order = load_order(order_id, buyer_id)
    if order["status"] not in (state.PAID, state.PARTIALLY_REFUNDED):
        raise InvalidState("Вернуть можно только оплаченный заказ")
    plan = _plan(order, items)
    reason = (reason or "").strip()[:250] or "Возврат по заявке покупателя"
    with transaction() as conn:
        cur = conn.execute(
            "INSERT INTO refunds(order_id,shop_id,kind,amount,lines_json,delivery,reason,status,requested_by,trace,"
            "created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (order_id, order["shop_id"], plan["kind"], f"{plan['amount']}", dumps(plan["lines"]), plan["delivery"], reason,
             "requested", buyer_id or "operator", "R" + secrets.token_hex(4), now(), now()))
        rid = int(cur.lastrowid or 0)
    audit.log(kind="refund", source="local", status="requested", shop_id=order["shop_id"], actor=buyer_id or "operator",
              tool="request_refund", args={"order_id": order_id, "items": items}, result={"id": rid, "amount": f"{plan['amount']}"})
    _track("refund_requested", order, kind=plan["kind"], amount=f"{plan['amount']}")
    return view(_row(rid))


def reject(rid: int, operator: str, note: str) -> dict[str, Any]:
    r = _row(rid)
    if r["status"] != "requested":
        raise InvalidState("Отклонить можно только заявку, по которой ещё не принято решение")
    _update(rid, status="rejected", decided_by=operator, note=(note or "")[:250])
    _track("refund_rejected", load_order(r["order_id"], None))
    return view(_row(rid))


def approve(rid: int, operator: str) -> dict[str, Any]:
    """Operator approves → create_refund through THIS shop's MCP connection."""
    from app.merchants.registry import gateway_for, get_shop
    from app.orders import receipt as rcpt

    r = _row(rid)
    if r["status"] != "requested":
        raise InvalidState(f"Возврат уже в статусе «{LABELS.get(r['status'], r['status'])}»")
    order = load_order(r["order_id"], None)
    att = _paid_attempt(order["order_id"])
    # the plan is recomputed from the order at approval time: the stored request cannot be tampered with
    items = [{"offer_id": ln["offer_id"], "quantity": ln["quantity"]} for ln in json.loads(r["lines_json"])]
    plan = _plan(order, items, exclude=rid)
    if r["delivery"] and not plan["delivery"]:
        raise InvalidState("Доставка уже возвращена другим возвратом")
    if not r["delivery"]:
        plan["amount"] -= money(plan["delivery"] or "0")
        plan["delivery"] = None
    if money(r["amount"]) != plan["amount"]:
        raise MandateViolation("Сумма заявки не совпадает с пересчётом по заказу: возврат не создаётся")
    gw = gateway_for(order["shop_id"])
    # YooKassa's refund list can lag right after a refund: take the larger of what YooKassa lists and what we
    # know was refunded through Prilavok, so a lagging list can never let the total exceed the payment.
    with connect() as conn:
        ours = sum((money(x[0]) for x in conn.execute(
            "SELECT amount FROM refunds WHERE order_id=? AND status IN ('pending','succeeded','unknown') AND id<>?",
            (order["order_id"], rid)).fetchall()), Decimal("0"))
    already = max(_remote_total(gw, att["payment_id"]), ours)
    if already + plan["amount"] > money(att["amount"]):
        raise MandateViolation(f"В ЮKassa уже возвращено {already} ₽: сумма возвратов превысила бы платёж {att['amount']} ₽")
    # everything that can fail locally is checked BEFORE the refund is marked as being created
    args: dict[str, Any] = {"payment_id": att["payment_id"], "amount": {"value": f"{plan['amount']}", "currency": "RUB"},
                            "description": f"{r['reason'][:200]} · Прилавок {order['order_id']} {r['trace']}"}
    rec = rcpt.build_refund(order, get_shop(order["shop_id"]), plan["lines"], plan["delivery"])
    if rec:
        args["receipt"] = rec
    try:
        with transaction() as conn:
            n = conn.execute("UPDATE refunds SET status='creating', decided_by=?, payment_id=?, updated_at=? "
                             "WHERE id=? AND status='requested'", (operator, att["payment_id"], now(), rid)).rowcount
    except sqlite3.IntegrityError as e:
        raise InvalidState("По этому заказу уже создаётся другой возврат: дождитесь его статуса") from e
    if n != 1:
        raise InvalidState("Заявку уже обработали параллельно")
    try:
        res = gw.call("create_refund", args)
    except UpstreamTimeout:
        _update(rid, status="unknown")
        return reconcile(rid)
    except UpstreamError as e:
        _update(rid, status="failed", note=str(e)[:250])
        raise
    got = res.get("amount") or {}
    if money(got.get("value", "0")) != plan["amount"] or got.get("currency") != "RUB":
        _update(rid, status="unknown", refund_id=res.get("id"), note="сумма в ответе ЮKassa не совпала с заявкой")
        audit.log(kind="policy", source="local", status="alert", shop_id=order["shop_id"], tool="create_refund",
                  args={"refund": rid}, result={"expected": f"{plan['amount']}", "got": got})
        raise MandateViolation("Сумма созданного возврата не совпала с заявкой: проверьте возврат в ЮKassa")
    _update(rid, status=_map(res.get("status")), refund_id=res.get("id"))
    _track("refund_approved", order, kind=r["kind"], amount=r["amount"])
    return refresh(rid)


def _remote_total(gw: Any, payment_id: str) -> Decimal:
    res = gw.call("get_refunds_list", {"payment_id": payment_id, "limit": 100})
    return sum((money((x.get("amount") or {}).get("value", "0")) for x in res.get("items", [])
                if x.get("status") in ("pending", "succeeded")), Decimal("0"))


def _map(status: str | None) -> str:
    return {"succeeded": "succeeded", "pending": "pending", "canceled": "canceled"}.get(status or "", "unknown")


def reconcile(rid: int) -> dict[str, Any]:
    """After a timeout: find the refund in YooKassa by its trace token instead of creating a second one."""
    from app.merchants.registry import gateway_for
    r = _row(rid)
    res = gateway_for(r["shop_id"]).call("get_refunds_list", {"payment_id": r["payment_id"], "limit": 100})
    hit = next((x for x in res.get("items", []) if r["trace"] in (x.get("description") or "")), None)
    if hit is None:
        from app.config import get_settings
        if now() - r["updated_at"] < get_settings().pending_unknown_grace_s and r["status"] == "unknown":
            # YooKassa lists a new refund with a delay: releasing the request now could let an operator approve it
            # again and refund twice. Stay «unknown» (it blocks a second refund); the worker checks again.
            return view(r)
        _update(rid, status="failed", note="после таймаута возврат в ЮKassa не найден — можно одобрить заново")
        with connect() as conn:
            conn.execute("UPDATE refunds SET status='requested' WHERE id=?", (rid,))
        return view(_row(rid))
    _update(rid, status=_map(hit.get("status")), refund_id=hit.get("id"))
    return refresh(rid)


def refresh(rid: int) -> dict[str, Any]:
    """Re-read the refund status from YooKassa (get_refund) and update the order."""
    from app.merchants.registry import gateway_for
    r = _row(rid)
    if r["refund_id"] and r["status"] in ("pending", "unknown", "succeeded"):
        res = gateway_for(r["shop_id"]).call("get_refund", {"id": r["refund_id"]})
        if money((res.get("amount") or {}).get("value", "0")) != money(r["amount"]):
            raise MandateViolation("Сумма возврата в ЮKassa не совпадает с заявкой")
        _update(rid, status=_map(res.get("status")))
    _sync_order(r["order_id"])
    return view(_row(rid))


def _sync_order(order_id: str) -> None:
    from app.payments.service import _set_status
    order = load_order(order_id, None)
    with connect() as conn:
        done = conn.execute("SELECT amount FROM refunds WHERE order_id=? AND status='succeeded'", (order_id,)).fetchall()
    total = sum((money(x[0]) for x in done), Decimal("0"))
    if total <= 0:
        return
    new = state.REFUNDED if total >= money(order["total"]) else state.PARTIALLY_REFUNDED
    if new != order["status"]:
        with transaction() as conn:
            _set_status(conn, order, new)


def refund_receipts(rid: int) -> dict[str, Any]:
    from app.merchants.registry import gateway_for
    r = _row(rid)
    if not r["refund_id"]:
        return {"receipts": []}
    gw = gateway_for(r["shop_id"])
    if gw.source == "simulator":
        return {"receipts": [], "note": "Симулятор: чеков нет"}
    res = gw.call("get_receipts", {"refund_id": r["refund_id"]})
    keep = ("id", "type", "status", "fiscal_document_number", "fiscal_storage_number", "fiscal_attribute", "registered_at")
    return {"receipts": [{k: x.get(k) for k in keep if x.get(k) is not None} for x in res.get("items", [])],
            "lines": [{"description": i.get("description"), "quantity": i.get("quantity"),
                       "amount": (i.get("amount") or {}).get("value")} for x in res.get("items", []) for i in x.get("items", [])]}


def for_order(order_id: str, buyer_id: str | None) -> list[dict[str, Any]]:
    load_order(order_id, buyer_id)
    with connect() as conn:
        rows = conn.execute("SELECT * FROM refunds WHERE order_id=? ORDER BY id", (order_id,)).fetchall()
    return [view(dict(x)) for x in rows]


def list_all(status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    q, p = "SELECT r.*, o.total AS order_total, s.name AS shop_name FROM refunds r JOIN orders o USING(order_id) " \
           "JOIN shops s ON s.shop_id=r.shop_id", []
    if status:
        q += " WHERE r.status=?"
        p.append(status)
    with connect() as conn:
        rows = conn.execute(q + " ORDER BY r.id DESC LIMIT ?", (*p, limit)).fetchall()
    return [view(dict(x)) | {"shop_name": x["shop_name"], "order_total": x["order_total"]} for x in rows]


def _track(name: str, order: dict[str, Any], **props: Any) -> None:
    if order["buyer_id"].startswith(("verify:", "bench:", "rt:")):
        return
    try:
        from app.analytics import events as ev
        ev.track(name, buyer_id=order["buyer_id"], channel=order.get("channel"), shop_id=order["shop_id"],
                 order_id=order["order_id"], **props)
    except PrilavokError:
        pass
