"""Feed health and «ИИ-видимость» of one shop — what an AI agent can honestly say about its products.

Everything here is computed from the shop's own catalog and the catalogs of the other connected shops:
no LLM, no invented benchmarks. The score formula is part of the answer, so a shop can see why it got its number.

Parts:
- completeness: which facts the feed gives an agent (stock, delivery/pickup rules, parameters, description, brand…);
- problems: concrete fixes with example products, sorted by how many score points they return;
- visibility: for each product type of the shop, how many of its offers reach the top of the search for that type;
- price position: for products that exist in other connected shops (same model), where this shop's price stands;
- market gaps (all shops, anonymous): what buyers searched for and found nothing.
"""
from __future__ import annotations

import json
import re
import statistics
import time
from decimal import Decimal, InvalidOperation
from typing import Any

from app.db import connect

# Points of the 0–100 score. Facts an agent needs to answer a buyer without «уточните у магазина».
WEIGHTS = {
    "availability": (25, "наличие (available в фиде)"),
    "buyable": (20, "хотя бы один способ получения: самовывоз или доставка с правилами"),
    "params": (15, "характеристики (не меньше 3 параметров)"),
    "description": (10, "описание (от 40 знаков)"),
    "vendor": (10, "бренд"),
    "category": (5, "категория"),
    "name": (10, "понятное название (12–120 знаков)"),
    "url": (5, "ссылка на страницу товара"),
}
_WORD = re.compile(r"[0-9A-Za-zА-Яа-яЁё]+")
_PII = re.compile(r"\d{6,}|@|https?://", re.I)


def _money(v: Any) -> Decimal | None:
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        return None
    return d if d > 0 else None


def _rows(shop_id: str) -> list[dict[str, Any]]:
    with connect() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM offers WHERE shop_id=?", (shop_id,)).fetchall()]


def _is_buyable(row: dict[str, Any]) -> bool:
    """Same rule as mandate.fulfillment_quote: pickup works unless the feed forbids it; delivery needs rules."""
    if json.loads(row.get("pickup_json") or "null") is not False:
        return True
    d = json.loads(row.get("delivery_json") or "null")
    return isinstance(d, list) and bool(d)


def _name_ok(name: str) -> bool:
    return 12 <= len(name.strip()) <= 120


def _flags(row: dict[str, Any]) -> dict[str, bool]:
    params = json.loads(row.get("params_json") or "{}")
    return {
        "availability": row.get("available") is not None,
        "buyable": _is_buyable(row),
        "params": len(params) >= 3,
        "description": len((row.get("description") or "").strip()) >= 40,
        "vendor": bool((row.get("vendor") or "").strip()),
        "category": bool((row.get("category") or "").strip()),
        "name": _name_ok(row.get("name") or ""),
        "url": bool((row.get("url") or "").strip()),
    }


FIXES = {
    "availability": ("Не указано наличие",
                     "В фиде у товара нет available=\"true/false\": агент вынужден писать «наличие требует подтверждения». "
                     "Добавьте атрибут available в каждый <offer>."),
    "buyable": ("Товар нельзя оформить",
                "Для товара запрещены и самовывоз, и доставка (или у доставки нет правил): оформить заказ не получится. "
                "Добавьте <delivery-options>/<pickup-options> или уберите запрет."),
    "params": ("Мало характеристик",
               "Агент сравнивает товары по характеристикам. Добавьте <param name=\"…\"> (мощность, размер, вес, материал…): "
               "не меньше трёх на товар."),
    "description": ("Нет описания", "Опишите товар и для чего он нужен: по описанию агент понимает запросы вроде «чем полить огород»."),
    "vendor": ("Не указан бренд", "Добавьте <vendor>: по бренду покупатели ищут и сравнивают."),
    "category": ("Нет категории", "Укажите <categoryId> с категорией из <categories>."),
    "name": ("Название слишком короткое или длинное",
             "Название должно говорить, что это: тип товара, бренд, модель (12–120 знаков)."),
    "url": ("Нет ссылки на товар", "Добавьте <url>: по ней покупатель сможет открыть страницу товара на вашем сайте."),
}


def completeness(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows) or 1
    flags = [_flags(r) for r in rows]
    cov = {k: round(sum(f[k] for f in flags) / n, 3) for k in WEIGHTS}
    score = round(sum(WEIGHTS[k][0] * cov[k] for k in WEIGHTS), 1) if rows else 0.0
    problems: list[dict[str, Any]] = []
    for k, (pts, _label) in WEIGHTS.items():
        bad = [r for r, f in zip(rows, flags, strict=True) if not f[k]]
        if not bad:
            continue
        title, how = FIXES[k]
        problems.append({"code": k, "title": title, "how_to_fix": how, "count": len(bad), "share": round(len(bad) / n, 3),
                         "points_back": round(pts * len(bad) / n, 1),
                         "examples": [{"offer_id": r["offer_id"], "name": r["name"][:80]} for r in bad[:3]]})
    # data traps independent of the score
    names: dict[str, int] = {}
    for r in rows:
        key = " ".join(_WORD.findall((r["name"] or "").lower()))
        names[key] = names.get(key, 0) + 1
    dups = sum(c for c in names.values() if c > 1)
    if dups:
        problems.append({"code": "duplicates", "title": "Повторяющиеся названия",
                         "how_to_fix": "Одинаковые названия сбивают агента: добавьте в название модель или объём.",
                         "count": dups, "share": round(dups / n, 3), "points_back": 0.0,
                         "examples": [{"offer_id": "", "name": k[:80]} for k, c in names.items() if c > 1][:3]})
    by_cat: dict[str, list[Decimal]] = {}
    for r in rows:
        p = _money(r["price"])
        if p is not None:
            by_cat.setdefault(r.get("category") or "", []).append(p)
    odd = []
    for r in rows:
        p = _money(r["price"])
        grp = by_cat.get(r.get("category") or "", [])
        if p is not None and len(grp) >= 5:
            med = Decimal(str(statistics.median(grp)))
            if p * 10 < med or p > med * 10:
                odd.append(r)
    if odd:
        problems.append({"code": "price_outlier", "title": "Цена сильно отличается от соседних товаров",
                         "how_to_fix": "Проверьте цену: она в 10 и более раз выше или ниже медианы своей категории. "
                                       "Возможно, ошибка в фиде (копейки вместо рублей, лишний ноль).",
                         "count": len(odd), "share": round(len(odd) / n, 3), "points_back": 0.0,
                         "examples": [{"offer_id": r["offer_id"], "name": f"{r['name'][:60]} — {r['price']} ₽"} for r in odd[:3]]})
    problems.sort(key=lambda p: -p["points_back"])
    return {"score": score, "coverage": cov, "problems": problems,
            "formula": [{"code": k, "points": pts, "what": what, "covered": cov[k]} for k, (pts, what) in WEIGHTS.items()]}


def _type_word(name: str) -> str | None:
    for w in _WORD.findall(name.lower().replace("ё", "е")):
        if len(w) >= 4 and not w.isdigit():
            return w
    return None


def visibility(shop_id: str, rows: list[dict[str, Any]], top: int = 10) -> dict[str, Any]:
    """For each product type (first meaningful word of the name): how many of the shop's offers are among the top
    `top` results of the plain search for that word. The same search the buyer's agent and the site use."""
    from app.catalog import search as catalog
    types: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        w = _type_word(r["name"] or "")
        if w:
            types.setdefault(w, []).append(r)
    out = []
    for w, mine in sorted(types.items(), key=lambda kv: -len(kv[1]))[:12]:
        hits = catalog.search(w, limit=30)
        shops_seen = {h["shop_id"] for h in hits[:top]}
        mine_ids = {r["offer_id"] for r in mine}
        in_top = sum(1 for h in hits[:top] if h["shop_id"] == shop_id and h["offer_id"] in mine_ids)
        out.append({"type": w, "my_offers": len(mine), "in_top": in_top, "top": top, "shops_in_top": len(shops_seen),
                    "market_hits": len(hits)})
    return {"query_type": "plain catalog search by product type", "types": out}


def price_position(shop_id: str, rows: list[dict[str, Any]], limit: int = 60) -> dict[str, Any]:
    """Same model in other connected shops (exact match by model code and brand/type): cheaper, same, pricier."""
    from app.catalog import match
    cheaper = same = pricier = 0
    worst: list[dict[str, Any]] = []
    checked = 0
    for r in rows[:400]:
        if checked >= limit:
            break
        mine = _money(r["price"])
        if mine is None or not match.codes(r["name"]):
            continue
        others = [c for c in match._candidates(r["name"]) if c["shop_id"] != shop_id and c.get("available") != 0
                  and match.classify(r["name"], c) == "exact" and _money(c["price"]) is not None]
        if not others:
            continue
        checked += 1
        best = min(others, key=lambda c: Decimal(str(c["price"])))
        bp = Decimal(str(best["price"]))
        tol = max(Decimal("20"), bp * Decimal("0.01"))
        if mine < bp - tol:
            cheaper += 1
        elif mine > bp + tol:
            pricier += 1
            worst.append({"offer_id": r["offer_id"], "name": r["name"][:80], "my_price": f"{mine}", "best_price": f"{bp}",
                          "best_shop": best.get("shop_name") or best["shop_id"], "gap": f"{mine - bp}"})
        else:
            same += 1
    worst.sort(key=lambda w: -Decimal(w["gap"]))
    return {"compared": checked, "cheaper": cheaper, "same": same, "pricier": pricier, "worst": worst[:5],
            "scope": "Сравнение только с магазинами, подключёнными к Прилавку, по точному совпадению модели."}


def market_gaps(days: int = 30, limit: int = 12) -> list[dict[str, Any]]:
    """What buyers asked for and found nothing — across all shops, anonymous: query text and counts only,
    no sessions, no buyer ids, service traffic excluded, anything that looks like a contact is dropped."""
    since = time.time() - days * 86400
    with connect() as conn:
        rows = conn.execute("SELECT props_json, session_id FROM events WHERE name='search_empty' AND ts>=? "
                            "AND COALESCE(buyer_id,'') NOT LIKE 'bench:%' AND COALESCE(buyer_id,'') NOT LIKE 'verify:%' "
                            "AND COALESCE(buyer_id,'') NOT LIKE 'rt:%'", (since,)).fetchall()
    agg: dict[str, set[str]] = {}
    shown: dict[str, int] = {}
    for r in rows:
        q = str(json.loads(r["props_json"] or "{}").get("query", "")).strip()
        if len(q) < 3 or _PII.search(q):
            continue
        key = " ".join(_WORD.findall(q.lower().replace("ё", "е")))
        if not key:
            continue
        agg.setdefault(key, set()).add(r["session_id"] or "")
        shown[key] = shown.get(key, 0) + 1
    top = sorted(agg, key=lambda k: (-len(agg[k]), -shown[k]))[:limit]
    return [{"query": k, "buyers": len(agg[k]), "searches": shown[k]} for k in top]


def report(shop_id: str) -> dict[str, Any]:
    rows = _rows(shop_id)
    out: dict[str, Any] = {"shop_id": shop_id, "offers": len(rows), "generated_at": time.time()}
    if not rows:
        return out | {"score": 0.0, "coverage": {}, "problems": [], "formula": [], "visibility": {"types": []},
                      "price_position": {"compared": 0}, "gaps": market_gaps()}
    return out | completeness(rows) | {"visibility": visibility(shop_id, rows), "price_position": price_position(shop_id, rows),
                                       "gaps": market_gaps()}
