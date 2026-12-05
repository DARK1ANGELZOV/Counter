"""Price check for a product seen on another site (browser extension, personal suggestions).

Deterministic, no LLM: the product name is matched against the catalogs of the shops
connected to Prilavok, then the price is compared.

Match levels:
- exact   — same model code (e.g. «П-800», «HR2470») and the same brand or product type;
- similar — same product type (e.g. any perforator), different or unknown model;
- none    — nothing comparable in the connected catalogs.

A verdict about «cheaper / more expensive» is given only for an exact match. For a similar
match we only show where the seen price sits among comparable offers. The comparison covers
only the shops connected to Prilavok, and every answer says so.
"""
from __future__ import annotations

import re
import statistics
from decimal import Decimal
from typing import Any
from urllib.parse import quote

from app.catalog.search import offer_public
from app.config import get_settings
from app.db import connect

_DASHES = re.compile(r"[‐-―−]")
# A model code: letters (≤5) + optional dash + a digit… («п-800», «зп-26-900», «ушм-125/900», «hr2470»),
# latin series with a space («gbh 2-26»), or a size («8x160»).
_CODE = re.compile(r"(?<![0-9a-zа-я])(?:[a-zа-я]{1,5}-?\d[\da-zа-я/\-]*|[a-z]{2,5} \d+(?:-\d+)+[a-zа-я]*"
                   r"|[a-z]{2,4} \d{3,5}[a-z]*|\d+x\d+)(?![0-9a-zа-я])")
_SUFFIX = re.compile(r"(?<=\d)[a-zа-я]{1,3}$")
_WORD = re.compile(r"[0-9a-zа-я]+")

BRANDS = {
    "вихрь": "вихрь", "vihr": "вихрь", "vikhr": "вихрь", "зубр": "зубр", "zubr": "зубр",
    "макита": "makita", "makita": "makita", "бош": "bosch", "bosch": "bosch",
    "интерскол": "интерскол", "interskol": "интерскол", "деволт": "dewalt", "девольт": "dewalt", "дэволт": "dewalt", "девалт": "dewalt", "dewalt": "dewalt",
    "метабо": "metabo", "metabo": "metabo", "хитачи": "hitachi", "hitachi": "hitachi", "hikoki": "hitachi",
    "patriot": "patriot", "патриот": "patriot", "ryobi": "ryobi", "dexp": "dexp", "aeg": "aeg",
}
# Product type by word stem. Order matters: the first type found in the name wins.
TYPES = [
    ("перфоратор", ("перфоратор", "перфорат")),
    ("ушм", ("ушм", "болгарк", "углошлиф")),
    ("дрель", ("дрель", "дрели", "шуруповерт", "шуруповёрт")),
    ("бур", ("бур", "буры", "буров", "сверл")),
    ("перчатки", ("перчат",)),
    ("смесь", ("смесь", "цемент")),
]


def norm(s: str) -> str:
    s = _DASHES.sub("-", (s or "").lower().replace("ё", "е").replace("×", "x"))
    s = re.sub(r"sds\s*\+", "sds-plus", s)
    return re.sub(r"(\d)\s*[xх]\s*(\d)", r"\1x\2", s)


def codes(s: str) -> set[str]:
    out = set()
    for m in _CODE.finditer(norm(s)):
        c = re.sub(r"[\s\-/]", "", m.group(0))
        if c.startswith("sds"):
            continue
        out.add(c)
    return out


def brand(s: str) -> str | None:
    for w in _WORD.findall(norm(s)):
        if w in BRANDS:
            return BRANDS[w]
    return None


def kind(s: str) -> str | None:
    words = _WORD.findall(norm(s))
    for t, stems in TYPES:
        for w in words:
            if any(w == st or (len(st) > 3 and w.startswith(st)) for st in stems):
                return t
    return None


def _fts_query(name: str) -> str:
    terms: set[str] = set()
    k = kind(name)
    if k:
        for st in dict(TYPES)[k]:
            terms.add(f'"{st}"*')
    b = brand(name)
    if b:
        for w, canon in BRANDS.items():
            if canon == b:
                terms.add(f'"{w}"*')
    for c in codes(name):
        for part in re.findall(r"\d+", c):
            if len(part) >= 2:
                terms.add(f'"{part}"*')
    return " OR ".join(sorted(terms))


def _candidates(name: str) -> list[dict[str, Any]]:
    q = _fts_query(name)
    if not q:
        return []
    with connect() as conn:
        rows = conn.execute(
            "SELECT o.*, s.name AS shop_name FROM offers_fts "
            "JOIN offers o ON o.shop_id=offers_fts.shop_id AND o.offer_id=offers_fts.offer_id "
            "JOIN shops s ON s.shop_id=o.shop_id AND s.status='active' "
            "WHERE offers_fts MATCH ? LIMIT 80", (q,)).fetchall()
    return [dict(r) for r in rows]


def _public(row: dict[str, Any]) -> dict[str, Any]:
    o = offer_public(row)
    base = get_settings().public_base_url.rstrip("/")
    return {k: o[k] for k in ("shop_id", "shop_name", "offer_id", "name", "price", "oldprice", "availability",
                              "total_with_cheapest_fulfillment", "cheapest_fulfillment")} | {
        "in_stock": not o["availability"].startswith("нет"),
        "prilavok_url": f"{base}/?q={quote(o['name'])}&from=ext"}


def _plural(n: int, one: str, few: str, many: str) -> str:
    m10, m100 = n % 10, n % 100
    word = one if m10 == 1 and m100 != 11 else few if 2 <= m10 <= 4 and not 12 <= m100 <= 14 else many
    return f"{n} {word}"


def _rub(v: Decimal) -> str:
    return f"{v:,.0f}".replace(",", " ") + " ₽"


def _code_match(a: set[str], b: set[str]) -> str | None:
    """'same' — identical model codes; 'variant' — same model, different letter suffix (e.g. ЗП-26-900ЭК)."""
    if a & b:
        return "same"
    if {_SUFFIX.sub("", x) for x in a} & {_SUFFIX.sub("", x) for x in b}:
        return "variant"
    return None


def classify(name: str, row: dict[str, Any]) -> str:
    """exact | variant | similar | none — how `row` (a catalog offer) relates to the product `name`."""
    target = f"{row['name']} {row.get('vendor') or ''}"
    cm = _code_match(codes(name), codes(row["name"]))
    in_brand, c_brand = brand(name), brand(target)
    in_kind, c_kind = kind(name), kind(row["name"])
    if cm and (in_brand is None or in_brand == c_brand) and (in_kind is None or in_kind == c_kind):
        return "exact" if cm == "same" else "variant"
    if in_kind and in_kind == c_kind:
        return "similar"
    return "none"


def check(name: str, price: Decimal, currency: str = "RUB") -> dict[str, Any]:
    name = (name or "").strip()[:300]
    with connect() as conn:
        n_shops, n_offers = conn.execute(
            "SELECT COUNT(DISTINCT s.shop_id), COUNT(o.offer_id) FROM shops s LEFT JOIN offers o ON o.shop_id=s.shop_id "
            "WHERE s.status='active'").fetchone()
    scope = (f"Сравнение только с магазинами, подключёнными к Прилавку: {_plural(n_shops, 'магазин', 'магазина', 'магазинов')}, "
             f"{_plural(n_offers, 'товар', 'товара', 'товаров')}.")
    out: dict[str, Any] = {"query": {"name": name, "price": f"{price}", "currency": currency},
                           "kind": kind(name), "brand": brand(name), "codes": sorted(codes(name)),
                           "level": "none", "exact": [], "similar": None, "verdict": None, "scope": scope}
    if currency != "RUB":
        out["verdict"] = {"code": "unsupported_currency", "text": "Цена не в рублях: сравнение не выполняется."}
        return out
    exact, similar = [], []
    for r in _candidates(name):
        lvl = classify(name, r)
        if lvl in ("exact", "variant"):
            exact.append(_public(r) | {"variant": lvl == "variant"})
        elif lvl == "similar":
            similar.append(_public(r))
    exact.sort(key=lambda o: Decimal(o["price"]))
    similar.sort(key=lambda o: Decimal(o["price"]))
    out["exact"] = exact[:5]
    if similar:
        prices = [Decimal(o["price"]) for o in similar]
        pos = "below" if price < min(prices) else "above" if price > max(prices) else "within"
        out["similar"] = {"count": len(similar), "min": f"{min(prices)}", "median": f"{statistics.median(prices)}",
                          "max": f"{max(prices)}", "position": pos, "cheapest": similar[:3]}
    buyable = [o for o in exact if o["in_stock"]]
    if buyable:
        out["level"] = "exact"
        best = buyable[0]
        bp = Decimal(best["price"])
        diff = price - bp
        tol = max(Decimal("20"), (bp * Decimal("0.01")).quantize(Decimal("1")))
        total = best["total_with_cheapest_fulfillment"]
        how = "с самовывозом" if best["cheapest_fulfillment"] == "pickup" else "с доставкой"
        caveat = (f" Внимание: в магазине модификация «{best['name']}» — комплектация может отличаться."
                  if best["variant"] else "")
        if diff > tol:
            out["verdict"] = {"code": "cheaper_in_prilavok", "saving": f"{diff}",
                              "text": f"Дешевле в «{best['shop_name']}»: {_rub(bp)} вместо {_rub(price)}, "
                                      f"экономия {_rub(diff)}. Итого {_rub(Decimal(total))} {how}.{caveat}"}
        elif diff < -tol:
            out["verdict"] = {"code": "cheaper_here", "saving": f"{-diff}",
                              "text": f"Здесь цена хорошая: в подключённых магазинах этот товар дороже "
                                      f"(от {_rub(bp)} в «{best['shop_name']}»).{caveat}"}
        else:
            out["verdict"] = {"code": "same_price",
                              "text": f"Цена такая же, как в «{best['shop_name']}» ({_rub(bp)}).{caveat}"}
    elif exact:
        out["level"] = "exact"
        out["verdict"] = {"code": "exact_out_of_stock",
                          "text": "Этот товар есть в подключённых магазинах, но сейчас его нет в наличии."}
    elif similar:
        out["level"] = "similar"
        s = out["similar"]
        where = {"below": "дешевле всех похожих", "above": "дороже всех похожих",
                 "within": "в диапазоне похожих"}[s["position"]]
        out["verdict"] = {"code": "similar_only",
                          "text": f"Точно такой модели в подключённых магазинах нет. Похожие товары: "
                                  f"{s['count']} шт. от {_rub(Decimal(s['min']))} до {_rub(Decimal(s['max']))}; "
                                  f"эта цена {where}."}
    else:
        out["verdict"] = {"code": "no_match", "text": "В подключённых магазинах нет такого или похожего товара."}
    return out
