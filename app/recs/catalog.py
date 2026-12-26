"""Today's catalog prepared for the recommender: types, brands, price places. Works for tens of thousands of products.

The parsed catalog is kept in memory, and every request first compares a checksum of prices, stock and shops with the database:
a changed price is seen at once, an unchanged catalog is not parsed again.
"""
from __future__ import annotations

import math
import re
import threading
from collections import Counter, OrderedDict, defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from app.catalog import match
from app.config import get_settings
from app.db import connect
from app.recs.taxonomy import KINDS, Kind, kind_of

TOOLS = ("rotary_hammer", "drill", "grinder")
SCOPES = 4                          # parsed catalogs kept in memory: the whole site + the shops whose widgets are in use
_GENERIC = {"", "товары", "товар", "каталог", "разное", "прочее", "другое", "без категории", "все товары", "goods", "other"}
_COLS = ("shop_id", "offer_id", "name", "price", "currency", "available", "vendor", "category", "params_json", "oldprice")


@lru_cache(maxsize=4096)
def kind(key: str) -> Kind:
    """A type from our dictionary or, for everything else, the category of the shop itself («cat:смартфоны»)."""
    return KINDS.get(key) or Kind(key.removeprefix("cat:"), "", key, 30)


@lru_cache(maxsize=65536)
def sort_of(name: str, category: str | None) -> str | None:
    if k := kind_of(name):
        return k
    c = " ".join((category or "").lower().split())
    return None if c in _GENERIC else f"cat:{c}"


@lru_cache(maxsize=65536)
def product_key(name: str, sort: str | None) -> str:
    """The same product in different shops → the same key."""
    if sort in TOOLS and (codes := match.codes(name)):
        return f"{sort}|{match.brand(name) or ''}|{'+'.join(sorted(codes))}"
    clean = re.sub(r"\(демо\)", " ", match.norm(name))
    return f"{sort}|{' '.join(re.findall(r'[0-9a-zа-я.]+', clean))}"


@lru_cache(maxsize=65536)
def model_words(name: str) -> frozenset[str]:
    """What names the model rather than the type: latin words and anything with a digit («rtx», «4060», «ti», «п-800»)."""
    return frozenset(w for w in re.findall(r"[0-9a-zа-я-]+", match.norm(name)) if re.search(r"\d|[a-z]", w))


@dataclass
class Product:
    key: str
    kind: str | None
    brand: str | None
    offers: list[dict[str, Any]] = field(default_factory=list)     # the best one first; without descriptions
    price: float = 0.0
    pct: float = .5                                                # place of the price inside its type, 0..1

    @property
    def best(self) -> dict[str, Any]:
        return self.offers[0]


class Catalog:
    """Read-only after construction: shared by requests."""

    def __init__(self, rows: list[Any]) -> None:
        self.products: dict[str, Product] = {}
        self.index: dict[tuple[str, str], str] = {}
        for r in rows:
            d = dict(zip(_COLS, r, strict=True))
            sort = sort_of(d["name"], d["category"])
            key = product_key(d["name"], sort)
            p = self.products.setdefault(key, Product(key, sort, (d["vendor"] or "").lower() or None))
            p.offers.append(d)
            self.index[(d["shop_id"], d["offer_id"])] = key
        self.by_kind: dict[str, list[Product]] = defaultdict(list)
        for p in self.products.values():
            p.offers.sort(key=lambda o: (o["available"] == 0, o["available"] is None, float(o["price"]), o["shop_id"]))
            p.price = float(p.best["price"])
            if p.kind:
                self.by_kind[p.kind].append(p)
        for items in self.by_kind.values():
            items.sort(key=lambda p: (p.price, p.key))
            lo, hi, last = items[0].price, items[-1].price, max(1, len(items) - 1)
            for n, p in enumerate(items):         # as in training: a share of the range in a small type, a rank in a big one
                p.pct = .5 if hi == lo else n / last if len(items) > 60 else (p.price - lo) / (hi - lo)
        self.brands = {p.brand for p in self.products.values() if p.brand}
        self.groups: dict[str, list[str]] = defaultdict(list)
        for k in self.by_kind:
            self.groups[kind(k).group].append(k)
        self._guess: dict[str, str | None] = {}

    def guess(self, text: str) -> str | None:
        """The type of a name or a query our dictionary does not know: what the most similar goods of the catalog mostly are."""
        words = re.findall(r"[0-9a-zа-яё]{3,}", text.lower())[:8]
        if not words:
            return None
        q = " ".join(words)
        if q not in self._guess:
            with connect() as conn:
                rows = conn.execute("SELECT shop_id,offer_id FROM offers_fts WHERE offers_fts MATCH ? ORDER BY rank LIMIT 10",
                                    (" OR ".join(f'"{w}"*' if len(w) < 6 else f'"{w[:-1]}"*' for w in words),)).fetchall()
            c = Counter(p.kind for r in rows if (k := self.index.get((r[0], r[1]))) and (p := self.products[k]).kind
                        and any(w[:5] in p.best["name"].lower() or w[:5] in (p.kind or "") for w in words))
            top = c.most_common(1)
            if len(self._guess) > 5000:
                self._guess.clear()
            self._guess[q] = top[0][0] if top and top[0][1] >= .6 * len(rows) else None
        return self._guess[q]


_kept: OrderedDict[tuple[str, str | None], tuple[Any, Catalog]] = OrderedDict()
_lock = threading.Lock()


def load(shop_id: str | None) -> Catalog:
    where = "FROM offers o JOIN shops s ON s.shop_id=o.shop_id AND s.status='active' WHERE o.currency='RUB'" + (" AND o.shop_id=?" if shop_id else "")
    args = (shop_id,) if shop_id else ()
    scope = (get_settings().db_path, shop_id)
    with connect() as conn:
        # rowid in the products makes the sums notice prices or stock swapped between two offers
        mark = tuple(conn.execute("SELECT count(*), total(o.updated_at), max(o.updated_at), total(o.price*(o.rowid%9973+1)), "
                                  "total(ifnull(o.available,2)*(o.rowid%9967+1)), total(ifnull(o.oldprice,0)*(o.rowid%9949+1)), "
                                  f"count(DISTINCT o.shop_id), total(length(o.name)) {where}", args).fetchone())
        with _lock:
            if (kept := _kept.get(scope)) and kept[0] == mark:
                _kept.move_to_end(scope)
                return kept[1]
        rows = conn.execute(f"SELECT {','.join('o.' + c for c in _COLS)} {where}", args).fetchall()
    cat = Catalog(rows)
    with _lock:
        _kept[scope] = (mark, cat)
        _kept.move_to_end(scope)
        while len(_kept) > SCOPES:
            _kept.popitem(last=False)
    return cat


def full_row(o: dict[str, Any]) -> dict[str, Any]:
    """The whole catalog row of a chosen offer, read at the moment of the answer."""
    with connect() as conn:
        r = conn.execute("SELECT o.*, s.name AS shop_name FROM offers o JOIN shops s ON s.shop_id=o.shop_id WHERE o.shop_id=? AND o.offer_id=?",
                         (o["shop_id"], o["offer_id"])).fetchone()
    return dict(r) if r else o


def price_gap(a: float, b: float) -> float:
    return abs(math.log(a / b)) if a > 0 and b > 0 else 0.0
