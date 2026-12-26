"""The buyer's history → «вернуться к товару» and «вам может подойти».

  history    views, cart, orders, searches of this buyer; optionally what the browser extension saw (used for this one
             answer, never stored)
  candidates every product on sale related to the history: same type, a type people buy together with it, co-visitation
  filters    in stock, not owned / in the cart / returned / hidden, price cap from the search, right size variant, PC parts
             compatible with the buyer's other parts
  ranking    gradient-boosted trees trained on real purchases (model.json) over app.recs.features
  output     up to eight products of the type being chosen and two of each accompanying type, each with the fact behind it; nothing related → nothing shown
"""
from __future__ import annotations

import json
import re
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.catalog import match, pc
from app.catalog.search import offer_public
from app.db import connect
from app.recs import covisit
from app.recs.features import BUY, CART, NAN, VIEW, Event, Item, Profile, Trees, vector
from app.recs.taxonomy import COMPLEMENTS, KINDS, PC_KINDS, REQUIRES, kind_of, kinds_in

DAY = 86400.0
HISTORY_DAYS, MAX_EVENTS = 180, 60
RESTOCK_DAYS = 60                 # a consumable bought more recently is not offered again
MIN_BUYERS = 200                  # own co-visitation is trusted only after that many people with 2+ products
SAME_MODEL = 2.0                  # a rule on top of the ranker (its training data had no names): the same model goes first
RELATED = .15                     # weaker links between product types are noise: such products are not shown
OWN, OTHER = 8, 2                # how many products of a type being chosen / of an accompanying type (3 and 1 cost 9 points of accuracy)
EDITORIAL = 1.5                   # weight of hand-written links on the scale of the learned ones
_TOOLS = ("rotary_hammer", "drill", "grinder")
_NOT_PEOPLE = ("bench:", "verify:", "rt:", "demo:")
_FIT = re.compile(r"мужск|женск")
_DDR = re.compile(r"ddr\d")


@lru_cache(maxsize=1)
def model() -> tuple[Trees, dict[str, dict[str, float]], dict[str, float]]:
    data = json.loads((Path(__file__).parent / "model.json").read_text(encoding="utf-8"))
    trans: dict[str, dict[str, float]] = {k: dict(v) for k, v in data["trans"].items()}
    for a, b, w, _ in COMPLEMENTS:
        if b not in trans.get(a, {}):          # learned links win over hand-written ones
            trans.setdefault(a, {})[b] = w * EDITORIAL
    return Trees(data), trans, data["cat_prior"]


def product_key(name: str, kind: str | None) -> str:
    """The same product in different shops → the same key."""
    if kind in _TOOLS and (codes := match.codes(name)):
        return f"{kind}|{match.brand(name) or ''}|{'+'.join(sorted(codes))}"
    clean = re.sub(r"\(демо\)", " ", match.norm(name))
    return f"{kind}|{' '.join(re.findall(r'[0-9a-zа-я.]+', clean))}"


def _model_words(name: str) -> set[str]:
    """What names the model rather than the type: latin words and anything with a digit («rtx», «4060», «ti», «п-800»)."""
    return {w for w in re.findall(r"[0-9a-zа-я-]+", match.norm(name)) if re.search(r"\d|[a-z]", w)}


@dataclass
class Product:
    key: str
    kind: str | None
    brand: str | None
    offers: list[dict[str, Any]] = field(default_factory=list)     # raw catalog rows, the best one first

    @property
    def best(self) -> dict[str, Any]:
        return self.offers[0]


def _load(shop_id: str | None) -> tuple[dict[str, Product], dict[tuple[str, str], str]]:
    """Today's catalog (never cached: price and stock are the current ones) grouped into products."""
    with connect() as conn:
        rows = conn.execute("SELECT o.*, s.name AS shop_name FROM offers o JOIN shops s ON s.shop_id=o.shop_id AND s.status='active' "
                            "WHERE o.currency='RUB'" + (" AND o.shop_id=?" if shop_id else ""), (shop_id,) if shop_id else ()).fetchall()
    products: dict[str, Product] = {}
    index: dict[tuple[str, str], str] = {}
    for r in rows:
        d = dict(r)
        kind = kind_of(d["name"])
        key = product_key(d["name"], kind)
        p = products.setdefault(key, Product(key, kind, (d["vendor"] or "").lower() or None))
        p.offers.append(d)
        index[(d["shop_id"], d["offer_id"])] = key
    for p in products.values():
        p.offers.sort(key=lambda o: (o["available"] == 0, o["available"] is None, float(o["price"]), o["shop_id"]))
    return products, index


@dataclass
class History:
    events: list[Event] = field(default_factory=list)
    names: dict[Any, tuple[str, str]] = field(default_factory=dict)      # key → (what to show, where from: view/cart/order/search/ext)
    paid: dict[str, tuple[float, str]] = field(default_factory=dict)     # kind → (time, name): really bought
    bought: set[str] = field(default_factory=set)                        # product keys
    returned: set[str] = field(default_factory=set)
    hidden: set[str] = field(default_factory=set)
    seen_price: dict[str, float] = field(default_factory=dict)
    caps: dict[str, float] = field(default_factory=dict)                 # kind → price limit from the latest search


def _history(buyer: str | None, products: dict[str, Product], index: dict[tuple[str, str], str], ext: list[dict[str, Any]],
             now: float) -> History:
    h = History()
    since = now - HISTORY_DAYS * DAY

    def add(ts: float, key: str, act: int, price: float, kind: str | None, brand: str | None, name: str, src: str) -> None:
        h.events.append(Event(ts, key, act, price, kind, brand))
        if src != "search":
            h.seen_price[key] = price
        h.names[key] = (name, src)

    if buyer:
        with connect() as conn:
            ev = conn.execute("SELECT ts,name,shop_id,props_json FROM events WHERE buyer_id=? AND ts>=? AND name IN "
                              "('offer_viewed','cart_added','search_performed','rec_hidden') ORDER BY ts DESC LIMIT 300", (buyer, since)).fetchall()
            orders = conn.execute("SELECT shop_id,status,items_json,created_at FROM orders WHERE buyer_id=? ORDER BY created_at DESC LIMIT 50",
                                  (buyer,)).fetchall()
        for r in reversed(ev):
            p = json.loads(r["props_json"] or "{}")
            if r["name"] == "search_performed":
                cap = p.get("max_price")
                for kind in sorted(wanted := kinds_in(str(p.get("query", ""))), key=lambda k: wanted[k]):   # the main one is the latest
                    # a search is an interest in a type, not in a product; the limit also tells the price level
                    add(r["ts"], f"search|{kind}", VIEW, float(cap) * .75 if cap else 0.0, kind, None, KINDS[kind].title, "search")
                    h.caps.pop(kind, None)
                    if cap:
                        h.caps[kind] = float(cap)
                continue
            found = index.get((r["shop_id"], str(p.get("offer_id"))))
            if found is None:
                continue                        # the product left the catalog
            key: str = found
            if r["name"] == "rec_hidden":
                h.hidden.add(key)
                continue
            q = products[key]
            add(r["ts"], key, CART if r["name"] == "cart_added" else VIEW, float(p.get("price") or q.best["price"]), q.kind, q.brand,
                q.best["name"], "cart" if r["name"] == "cart_added" else "view")
        for o in reversed(orders):
            for it in json.loads(o["items_json"]):
                sort = kind_of(it["name"])
                key = index.get((o["shop_id"], it["offer_id"])) or product_key(it["name"], sort)
                brand = products[key].brand if key in products else None
                if o["status"] == "refunded":
                    h.returned.add(key)
                    continue
                done = o["status"] == "paid"
                if done:
                    h.bought.add(key)
                    if sort:
                        h.paid[sort] = (o["created_at"], it["name"])
                add(o["created_at"], key, BUY if done else CART, float(it["price"]), sort, brand, it["name"], "order" if done else "cart")
    brands = {p.brand for p in products.values() if p.brand}
    for x in ext:
        seen = kind_of(x["name"])
        words = set(re.findall(r"[0-9a-zа-я]+", x["name"].lower()))
        if seen:
            key = product_key(x["name"], seen)
            add(min(float(x["ts"]), now), key, VIEW, float(x["price"]), seen, next((b for b in sorted(brands) if b in words), None), x["name"], "ext")
    h.events.sort(key=lambda e: e.ts)
    h.events = [e for e in h.events if e.ts >= since][-MAX_EVENTS:]
    return h


# ---- co-visitation of this site's own visitors
_warm: dict[str, Any] = {"at": 0.0, "links": None, "pop": None}
_warm_lock = threading.Lock()


def warm(index: dict[tuple[str, str], str], now: float) -> tuple[covisit.Links | None, dict[Any, float] | None]:
    """Links between products from real visitors, rebuilt every 10 minutes. None until there are enough people: with a handful
    of visitors such links are coincidences, and the ranker was trained to work without them."""
    with _warm_lock:
        if now - _warm["at"] > 600:
            with connect() as conn:
                rows = conn.execute("SELECT ts,buyer_id,name,shop_id,json_extract(props_json,'$.offer_id') AS oid FROM events "
                                    "WHERE name IN ('offer_viewed','cart_added') AND ts>=? AND buyer_id IS NOT NULL ORDER BY ts",
                                    (now - HISTORY_DAYS * DAY,)).fetchall()
                paid = conn.execute("SELECT created_at,buyer_id,shop_id,items_json FROM orders WHERE status='paid' AND created_at>=?",
                                    (now - HISTORY_DAYS * DAY,)).fetchall()
            per: dict[str, list[tuple[float, Any, int]]] = defaultdict(list)
            for r in rows:
                if not r["buyer_id"].startswith(_NOT_PEOPLE) and (k := index.get((r["shop_id"], str(r["oid"])))):
                    per[r["buyer_id"]].append((r["ts"], k, CART if r["name"] == "cart_added" else VIEW))
            for r in paid:
                if r["buyer_id"] in per:         # an order without a single page event is an automated one
                    per[r["buyer_id"]] += [(r["created_at"], k, BUY) for it in json.loads(r["items_json"])
                                           if (k := index.get((r["shop_id"], it["offer_id"])))]
            people = [sorted(v, key=lambda e: e[0]) for v in per.values()]
            enough = sum(len({e[1] for e in v}) > 1 for v in people) >= MIN_BUYERS
            pop, links = covisit.build(people, now) if enough else (None, None)
            _warm.update(at=now, links=links, pop=pop)
        return _warm["links"], _warm["pop"]


def _ranks(values: dict[str, float]) -> dict[str, float]:
    order = sorted(values, key=lambda k: -values[k])
    return {k: 1 - n / len(order) for n, k in enumerate(order)}


# ---- filters
class _Filter:
    def __init__(self, h: History, products: dict[str, Product], cart: set[str], now: float) -> None:
        self.h, self.products, self.cart, self.now = h, products, cart, now
        self.cart_groups = {KINDS[k].group for c in cart if (k := products[c].kind) and not KINDS[k].consumable}
        self.had = {e.cat for e in h.events} | {products[c].kind for c in cart}
        self.fit = next((m.group(0) for e in reversed(h.events) if (m := _FIT.search(h.names[e.key][0].lower()))), None)
        self.build: dict[str, dict[str, Any] | None] = {}
        self.ddr: str | None = None
        for strength in (VIEW, CART, BUY):       # a bought part outweighs the one in the cart, that one a viewed one
            for e in h.events:
                if e.cat in PC_KINDS and e.key in products and (e.act == strength or (strength == CART and e.key in cart)):
                    self.build[e.cat] = pc._offer(products[e.key].best)
        for c in cart:
            if (k := products[c].kind) in PC_KINDS and k:
                self.build[k] = pc._offer(products[c].best)
        for e in h.events:
            if e.cat == "ram" and (m := _DDR.search(h.names[e.key][0].lower())):
                self.ddr = m.group(0)

    def _pc_ok(self, p: Product) -> bool:
        assert p.kind
        others = {k: v for k, v in self.build.items() if k != p.kind}
        if p.kind == "ram" and not {"cpu", "mb"} & others.keys():
            return bool(self.ddr and self.ddr in p.best["name"].lower())      # the memory type is unknown: do not guess
        cpu = others.get("cpu")
        if p.kind == "cool" and (pc._p(cpu, "Кулер в комплекте") or "").lower().startswith("есть"):
            return False                          # the processor already comes with a cooler
        before = {(c["check"], c["detail"]) for c in pc.check(dict(others)) if c["status"] == "fail"}
        return all(c["status"] != "fail" or (c["check"], c["detail"]) in before
                   for c in pc.check({**others, p.kind: pc._offer(p.best)}))

    def ok(self, p: Product) -> bool:
        h, kind = self.h, p.kind
        if kind is None or p.best["available"] == 0 or p.key in self.cart or p.key in h.returned or p.key in h.hidden:
            return False
        k, own = KINDS[kind], h.paid.get(kind)
        same = [(t, KINDS[x]) for x, (t, _) in h.paid.items() if KINDS[x].group == k.group]
        if k.consumable:
            if own and self.now - own[0] < RESTOCK_DAYS * DAY:
                return False
        elif own and not k.life_days:
            return False
        elif any(self.now - t < (x.life_days or 10 ** 6) * DAY for t, x in same):
            return False                          # this sort of thing is bought already and is not worn out yet
        if k.group in self.cart_groups:
            return False
        cap = h.caps.get(kind) or min((c for x, c in h.caps.items() if KINDS[x].group == k.group), default=None)   # the same need, the same budget
        if cap and float(p.best["price"]) > cap:
            return False
        fit = _FIT.search(p.best["name"].lower())
        if fit and self.fit and fit.group(0) != self.fit:
            return False
        if kind in REQUIRES and REQUIRES[kind][0] not in self.had:
            return False
        return kind not in PC_KINDS or self._pc_ok(p)


# ---- answer
def _card(p: Product) -> dict[str, Any]:
    o = offer_public(p.best)
    o["other_shops"] = sum(x["available"] != 0 for x in p.offers[1:])
    return o


def _reason(p: Product, h: History, prof: Profile, trans: dict[str, dict[str, float]], links: covisit.Links | None) -> dict[str, Any]:
    """The strongest true fact behind the recommendation: a code for the page and the name it refers to."""
    recent = [e for e in reversed(h.events)]
    if links:
        for e in recent[:5]:
            if any(j == p.key for j, _ in links.get(e.key, ())[:10]):
                return {"code": "together", "name": h.names[e.key][0]}
    same = next((e for e in recent if e.cat == p.kind), None) or next(
        (e for e in recent if e.cat and KINDS[e.cat].group == KINDS[p.kind or ""].group), None)
    if same:
        name, src = h.names[same.key]
        if src == "search":
            return {"code": "search", "name": name}
        out: dict[str, Any] = {"code": {"ext": "similar_ext", "order": "again", "cart": "similar"}.get(src, "similar"), "name": name}
        if src != "order" and same.price - float(p.best["price"]) >= max(20.0, same.price * .02):
            out["cheaper"] = round(same.price - float(p.best["price"]))
        return out
    best = max(recent, key=lambda e: trans.get(e.cat or "", {}).get(p.kind or "", 0.0))
    name, src = h.names[best.key]
    return {"code": "goes_with_search" if src == "search" else "goes_with", "name": name}


def recommend(buyer: str | None, *, shop_id: str | None = None, ext: list[dict[str, Any]] | None = None,
              cart: list[tuple[str, str]] | None = None, focus: tuple[str, str] | None = None, limit: int = 10) -> dict[str, Any]:
    now = time.time()
    trees, trans, prior = model()
    products, index = _load(shop_id)
    h = _history(buyer, products, index, ext or [], now)
    in_cart = {k for c in cart or [] if (k := index.get(c))}
    for k in in_cart:                             # the cart lives in the browser: the page tells what is in it right now
        q = products[k]
        if not any(e.key == k and e.act == CART for e in h.events):
            h.events.append(Event(now, k, CART, float(q.best["price"]), q.kind, q.brand))
            h.names[k] = (q.best["name"], "cart")
    if focus and (k := index.get(focus)):         # the product page: this product is what the buyer looks at now
        q = products[k]
        h.events = [e for e in h.events if e.key != k] + [Event(now, k, VIEW, float(q.best["price"]), q.kind, q.brand)]
        h.names[k] = (q.best["name"], "view")
    if not h.events:
        return {"again": [], "for_you": [], "deals": _deals(products, limit), "history": 0, "learned": False}

    links, pop = warm(index if not shop_id else _load(None)[1], now)
    by_kind: dict[str, list[float]] = defaultdict(list)
    for p in products.values():
        if p.kind:
            by_kind[p.kind].append(float(p.best["price"]))

    def pct(p: Product) -> float:
        lo, hi = min(by_kind[p.kind or ""]), max(by_kind[p.kind or ""])
        return .5 if hi == lo else (float(p.best["price"]) - lo) / (hi - lo)

    prof = Profile(h.events, now, trans, {k: pct(p) for k, p in products.items() if p.kind and k in {e.key for e in h.events}})
    cv = covisit.score(links, prof.order_i) if links else None
    cv_max = max(cv.values(), default=0.0) if cv else 0.0
    flt = _Filter(h, products, in_cart, now)
    pop_all = _ranks(pop) if pop else {}
    pop_cat: dict[str, float] = {}
    if pop:
        groups: dict[str | None, dict[str, float]] = defaultdict(dict)
        for k, v in pop.items():
            if k in products:
                groups[products[k].kind][k] = v
        for g in groups.values():
            pop_cat |= _ranks(g)
    seen_words = [(e.cat, _model_words(h.names[e.key][0])) for e in h.events[-10:] if h.names[e.key][1] != "search"]
    ranked = []
    seen_groups = {KINDS[c].group for c in prof.cat_w}     # a robot vacuum and a cordless one answer the same need
    for p in products.values():
        if p.kind is None or p.key in prof.item or not flt.ok(p):
            continue
        related = KINDS[p.kind].group in seen_groups or prof.trans_max.get(p.kind, 0.0) >= RELATED or bool(cv and cv.get(p.key))
        if not related:
            continue
        row = vector(prof, Item(p.key, p.kind, p.brand, float(p.best["price"]), pct(p)), cv, cv_max,
                     pop_cat.get(p.key, 0.0) if pop else NAN, pop_all.get(p.key, 0.0) if pop else NAN, prior.get(p.kind, .6))
        words = _model_words(p.best["name"])
        near = max((len(words & w) / len(words | w) for k, w in seen_words if k == p.kind and words | w), default=0.0)
        ranked.append((trees.score(row) + SAME_MODEL * near, p))
    ranked.sort(key=lambda x: (-x[0], float(x[1].best["price"]), x[1].key))
    chosen: list[tuple[float, Product]] = []
    per_group: dict[str, int] = defaultdict(int)
    for s, p in ranked:
        grp = KINDS[p.kind or ""].group
        # the choice stays wide for the type the buyer is choosing, accompanying types only add to it
        if per_group[grp] >= (OWN if grp in seen_groups else OTHER) or (p.kind in PC_KINDS and not flt._pc_ok(p)):
            continue
        per_group[grp] += 1
        if p.kind in PC_KINDS and p.kind not in flt.build:
            flt.build[p.kind] = pc._offer(p.best)         # the next parts must also fit the one just recommended
        chosen.append((s, p))
        if len(chosen) >= limit:
            break
    for_you = [_card(p) | {"score": round(s, 3), "reason": _reason(p, h, prof, trans, links)} for s, p in chosen]

    again = []
    for k in prof.order_i:
        q2 = products.get(k)
        if not q2 or k in h.bought or (focus and index.get(focus) == k) or not flt.ok(q2):
            continue
        c = _card(q2)
        was = h.seen_price.get(k)
        if was and was - float(q2.best["price"]) >= 1:
            c["cheaper_by"] = round(was - float(q2.best["price"]))
        again.append(c | {"reason": {"code": "seen_" + h.names[k][1]}, "w": prof.item[k][1]})
    again.sort(key=lambda c: -bool(c.pop("w")))           # left in the cart first, then the latest viewed
    return {"again": again[:4], "for_you": for_you, "deals": [] if for_you or again else _deals({k: p for k, p in products.items() if k not in in_cart | h.hidden | h.bought | h.returned}, limit),
            "history": len(prof.item), "learned": bool(links)}


def _deals(products: dict[str, Product], limit: int) -> list[dict[str, Any]]:
    """Nothing is known about the visitor: not a guess about taste, just real discounts from the shops' feeds."""
    rows = [(1 - float(p.best["price"]) / float(p.best["oldprice"]), p) for p in products.values()
            if p.kind and p.best["available"] == 1 and p.best["oldprice"] and float(p.best["oldprice"]) > float(p.best["price"])]
    out, groups = [], set()
    for _, p in sorted(rows, key=lambda x: (-x[0], x[1].key)):
        g = KINDS[p.kind or ""].group
        if g not in groups:
            groups.add(g)
            out.append(_card(p) | {"reason": {"code": "discount"}})
    return out[:min(limit, 4)]
