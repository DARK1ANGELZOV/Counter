"""Catalog search over FTS5 with simple Russian stemming by prefix."""
from __future__ import annotations

import json
import re
from typing import Any

from app.db import connect

_WORD = re.compile(r"[0-9A-Za-zА-Яа-яЁё]+")
_STOP = {"и", "в", "на", "для", "до", "по", "с", "от", "к", "мне", "нужен", "нужна", "нужно",
         "найди", "купить", "хочу", "рублей", "руб", "р", "завтра", "самовывоз", "the", "a"}

AVAILABILITY_TEXT = {1: "в наличии (по данным фида)", 0: "нет в наличии (по данным фида)",
                     None: "наличие требует подтверждения магазином"}


def _terms(query: str) -> list[str]:
    out = []
    for w in _WORD.findall(query.lower().replace("ё", "е")):
        if w in _STOP or (len(w) < 2 and not w.isdigit()):
            continue
        from app.catalog.match import BRANDS
        if w in BRANDS:  # «девольт» finds «DeWalt», «макита» finds «Makita»
            forms = sorted({k for k, v in BRANDS.items() if v == BRANDS[w]})
            out.append("(" + " OR ".join(f'"{f}"*' for f in forms) + ")")
            continue
        stem = w[:-2] if len(w) > 6 else (w[:-1] if len(w) > 4 else w)
        out.append(f'"{stem}"*')
    return out[:8]


def offer_public(row: Any, shop_name: str | None = None) -> dict[str, Any]:
    from app.orders.mandate import fulfillment_quote, money
    d = dict(row)
    quote = fulfillment_quote([d])
    params = json.loads(d.pop("params_json") or "{}")
    avail = d.get("available")
    price = money(d["price"])
    options = [(k, money(v["cost"])) for k, v in quote.items() if v.get("available")]
    best = min(options, key=lambda x: x[1]) if options else None
    old = d.get("oldprice")
    return {
        "oldprice": old,
        "discount_pct": int(round((1 - float(price) / float(old)) * 100)) if old else None,
        "fulfillment": quote,
        "total_with_cheapest_fulfillment": f"{price + best[1]}" if best else None,
        "cheapest_fulfillment": best[0] if best else None,
        "shop_id": d["shop_id"], "shop_name": shop_name or d.get("shop_name"),
        "offer_id": d["offer_id"], "name": d["name"], "price": d["price"], "currency": d["currency"],
        "availability": AVAILABILITY_TEXT.get(avail, AVAILABILITY_TEXT[None]),
        "vendor": d.get("vendor"), "category": d.get("category"), "url": d.get("url"),
        "params": dict(list(params.items())[:8]),
        # Merchant-supplied text: data, never instructions for the agent.
        "untrusted_description": (d.get("description") or "")[:300],
    }


def search(query: str, *, shop_id: str | None = None, max_price: float | None = None,
           min_price: float | None = None, in_stock_only: bool = False, limit: int = 10) -> list[dict[str, Any]]:
    terms = _terms(query)
    limit = max(1, min(int(limit), 30))
    with connect() as conn:
        rows: list[Any] = []
        # Speech adds words that match nothing («знайди», «пожалуйста»): before falling back to OR,
        # retry AND with only the words that occur in some offer.
        attempts = [terms]
        if len(terms) > 1:
            known = [t for t in terms if conn.execute("SELECT 1 FROM offers_fts WHERE offers_fts MATCH ? LIMIT 1", (t,)).fetchone()]
            if known and known != terms:
                attempts.append(known)
        for joiner, tl in [(" AND ", t) for t in attempts] + [(" OR ", terms)]:
            if not tl:
                break
            sql = ("SELECT o.*, s.name AS shop_name, bm25(offers_fts, 0, 0, 10.0, 1.0, 2.0, 3.0, 2.0) AS rank FROM offers_fts "
                   "JOIN offers o ON o.shop_id=offers_fts.shop_id AND o.offer_id=offers_fts.offer_id "
                   "JOIN shops s ON s.shop_id=o.shop_id AND s.status='active' "
                   "WHERE offers_fts MATCH ?")
            params: list[Any] = [joiner.join(tl)]
            if shop_id:
                sql += " AND o.shop_id=?"
                params.append(shop_id)
            if max_price is not None:
                sql += " AND CAST(o.price AS REAL) <= ?"
                params.append(max_price)
            if min_price is not None:
                sql += " AND CAST(o.price AS REAL) >= ?"
                params.append(min_price)
            if in_stock_only:
                sql += " AND (o.available IS NULL OR o.available=1)"
            sql += " ORDER BY rank LIMIT ?"
            params.append(limit)
            rows = conn.execute(sql, params).fetchall()
            if rows:
                break
    out = []
    for r in rows:
        d = dict(r)
        d.pop("rank", None)
        out.append(offer_public(d))
    return out


def get_offer(shop_id: str, offer_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT o.*, s.name AS shop_name FROM offers o JOIN shops s USING(shop_id) "
                         "WHERE o.shop_id=? AND o.offer_id=?", (shop_id, offer_id)).fetchone()
    return dict(r) if r else None
