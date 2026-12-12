"""Shop cabinet: each shop logs in with its own key and sees only its own data.

The key is shown once (when the shop connects or the operator reissues it); only its SHA-256 is stored.
What the shop sees: its orders (buyers anonymised), its refund requests with approve/reject (money moves only on
approval — the same refunds.approve as the operator), its YooKassa notifications, and DEMAND from поручения:
how many buyers wait for which of its products and at what price — a direct signal for pricing.
"""
from __future__ import annotations

import hashlib
import secrets
import statistics
from decimal import Decimal
from typing import Any

from app.db import connect
from app.errors import NotFound


def _hash(key: str) -> str:
    return hashlib.sha256(("prilavok-shop:" + key).encode()).hexdigest()


def issue_key(shop_id: str) -> str:
    key = "shop_" + secrets.token_urlsafe(24)
    with connect() as conn:
        n = conn.execute("UPDATE shops SET merchant_key_hash=? WHERE shop_id=?", (_hash(key), shop_id)).rowcount
    if n != 1:
        raise NotFound("Магазин не найден")
    return key


def shop_by_key(key: str | None) -> str | None:
    if not key or not key.startswith("shop_") or len(key) > 80:
        return None
    with connect() as conn:
        r = conn.execute("SELECT shop_id FROM shops WHERE merchant_key_hash=? AND status='active'", (_hash(key),)).fetchone()
    return str(r[0]) if r else None


def overview(shop_id: str) -> dict[str, Any]:
    from app.merchants import registry
    from app.payments import service
    shop = registry.public_shop(registry.get_shop(shop_id))
    with connect() as conn:
        st = conn.execute("SELECT COUNT(*), SUM(status IN ('paid','partially_refunded','refunded')), "
                          "COALESCE(SUM(CASE WHEN status IN ('paid','partially_refunded','refunded') THEN CAST(total AS REAL) END),0) "
                          "FROM orders WHERE shop_id=? AND buyer_id NOT LIKE 'bench:%' AND buyer_id NOT LIKE 'verify:%'",
                          (shop_id,)).fetchone()
        pending_refunds = conn.execute("SELECT COUNT(*) FROM refunds WHERE shop_id=? AND status='requested'", (shop_id,)).fetchone()[0]
    return {"shop": shop, "orders": st[0], "paid": int(st[1] or 0), "paid_amount": f"{Decimal(str(st[2])):.2f}",
            "conversion_pct": round(100 * (st[1] or 0) / st[0], 1) if st[0] else None,
            "refunds_waiting": pending_refunds, "webhook": service.webhook_stats(shop_id)}


def widget_stats(shop_id: str) -> dict[str, Any]:
    """The shop's own widget in numbers: dialogs, searches, orders and payments of the buyers who opened it.
    Counted from sessions created with this shop as the scope; service traffic is excluded."""
    real = "buyer_id NOT LIKE 'bench:%' AND buyer_id NOT LIKE 'verify:%' AND buyer_id NOT LIKE 'rt:%' AND buyer_id NOT LIKE 'demo:%'"
    asked = ("(transcript_json <> '[]' OR session_id IN (SELECT session_id FROM events WHERE name IN ('search_performed','query_submitted') "
             "AND session_id IS NOT NULL))")
    with connect() as conn:  # a dialog counts once the buyer asked something; opening the widget is not a dialog
        rows = conn.execute(f"SELECT session_id, buyer_id, created_at FROM chat_sessions WHERE scope_shop=? AND {real} AND {asked}", (shop_id,)).fetchall()
        if not rows:
            return {"dialogs": 0, "searches": 0, "orders": 0, "paid": 0, "paid_amount": "0.00", "since": None}
        ids, buyers = [r[0] for r in rows], sorted({r[1] for r in rows})
        qs, qb = ",".join("?" * len(ids)), ",".join("?" * len(buyers))
        searches = conn.execute(f"SELECT COUNT(*) FROM events WHERE name='search_performed' AND session_id IN ({qs})", ids).fetchone()[0]
        o = conn.execute("SELECT COUNT(*), SUM(status IN ('paid','partially_refunded','refunded')), "
                         "COALESCE(SUM(CASE WHEN status IN ('paid','partially_refunded','refunded') THEN CAST(total AS REAL) END),0) "
                         f"FROM orders WHERE shop_id=? AND buyer_id IN ({qb})", [shop_id, *buyers]).fetchone()
    return {"dialogs": len(ids), "searches": searches, "orders": o[0], "paid": int(o[1] or 0),
            "paid_amount": f"{Decimal(str(o[2])):.2f}", "since": min(r[2] for r in rows)}


def orders(shop_id: str, limit: int = 50) -> list[dict[str, Any]]:
    from app.orders.checkout import order_view
    with connect() as conn:
        ids = [r[0] for r in conn.execute("SELECT order_id FROM orders WHERE shop_id=? ORDER BY created_at DESC LIMIT ?",
                                          (shop_id, limit))]
    out: list[dict[str, Any]] = []
    keep = ("order_id", "status", "status_text", "items", "total", "fulfillment", "channel", "receipt_to", "payment_attempts")
    for oid in ids:
        o = order_view(oid, None)
        o.pop("cart_hash", None)  # the buyer's mandate code is not the shop's business
        out.append({str(k): o[k] for k in keep if k in o})
    return out


def refunds(shop_id: str) -> list[dict[str, Any]]:
    from app.payments import refunds as rf
    with connect() as conn:
        rows = conn.execute("SELECT * FROM refunds WHERE shop_id=? ORDER BY id DESC LIMIT 100", (shop_id,)).fetchall()
    return [rf.view(dict(r)) for r in rows]


def refund_shop(rid: int) -> str | None:
    with connect() as conn:
        r = conn.execute("SELECT shop_id FROM refunds WHERE id=?", (rid,)).fetchone()
    return str(r[0]) if r else None


def demand(shop_id: str) -> list[dict[str, Any]]:
    """Active поручения on this shop's products: anonymous counts and target prices."""
    from app.catalog import search as catalog
    with connect() as conn:
        rows = conn.execute("SELECT offer_id, max_price, quantity, auto_saved_id FROM watches "
                            "WHERE shop_id=? AND offer_id IS NOT NULL AND status='active'", (shop_id,)).fetchall()
    by: dict[str, list[Any]] = {}
    for r in rows:
        by.setdefault(r["offer_id"], []).append(r)
    out = []
    for oid, ws in by.items():
        o = catalog.get_offer(shop_id, oid)
        targets = [Decimal(w["max_price"]) for w in ws]
        out.append({"offer_id": oid, "name": o["name"] if o else oid, "price": str(o["price"]) if o else None,
                    "buyers": len(ws), "units": sum(int(w["quantity"]) for w in ws), "auto": sum(1 for w in ws if w["auto_saved_id"]),
                    "target_max": f"{max(targets):.2f}", "target_median": f"{Decimal(str(statistics.median(targets))):.2f}",
                    "note": "При цене не выше target_max сработает хотя бы одно поручение; автопокупки оплатятся сразу."})
    return sorted(out, key=lambda x: -x["buyers"])
