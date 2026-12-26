"""The buyer's history → «вернуться к товару» and «вам может подойти».

  history    views, cart, orders, searches of this buyer; optionally what the browser extension saw (used for this one
             answer, never stored)
  candidates every product on sale related to the history: same type, a type people buy together with it, co-visitation
  filters    in stock, not owned / in the cart / returned / hidden, price cap from the search, right size variant, PC parts
             compatible with the buyer's other parts
  ranking    gradient-boosted trees trained on real purchases (model.json) over app.recs.features
  output     up to eight products of the type being chosen and one of each accompanying type, each with the fact behind it; nothing related → nothing shown
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.catalog import pc
from app.catalog.search import offer_public
from app.db import connect
from app.recs import covisit
from app.recs.catalog import Catalog, Product, full_row, load, model_words, price_gap, product_key
from app.recs.catalog import kind as kind_info
from app.recs.features import BUY, CART, NAN, VIEW, Event, Item, Profile, Trees, vector
from app.recs.taxonomy import COMPLEMENTS, PC_KINDS, REQUIRES, kind_of, kinds_in

DAY = 86400.0
HISTORY_DAYS, MAX_EVENTS = 180, 60
RESTOCK_DAYS = 60                 # a consumable bought more recently is not offered again
MIN_BUYERS = 200                  # own co-visitation is trusted only after that many people with 2+ products
SAME_MODEL = 2.0                  # a rule on top of the ranker (its training data had no names): the same model goes first
RELATED = .15                     # weaker links between product types are noise: such products are not shown
OWN, OTHER = 8, 1                # how many products of a type being chosen / of an accompanying type (bench/recs/train.py)
AGAIN, NEW = 6, 12                # places on the two shelves, chosen in the same benchmark
NEAR, SIDE = 80, 12               # how many products of an own / of a linked type go to the ranker in a big catalog
EDITORIAL = 1.5                   # weight of hand-written links on the scale of the learned ones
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


@dataclass
class History:
    events: list[Event] = field(default_factory=list)
    names: dict[Any, tuple[str, str]] = field(default_factory=dict)      # key → (what to show, where from: view/cart/order/search/ext)
    paid: dict[str, tuple[float, str]] = field(default_factory=dict)     # kind → (time, name): really bought
    bought: set[str] = field(default_factory=set)                        # product keys
    again: dict[str, bool] = field(default_factory=dict)                 # bought, then opened or put in the cart once more
    returned: set[str] = field(default_factory=set)
    hidden: set[str] = field(default_factory=set)
    seen_price: dict[str, float] = field(default_factory=dict)
    caps: dict[str, float] = field(default_factory=dict)                 # kind → price limit from the latest search


def _history(buyer: str | None, cat: Catalog, ext: list[dict[str, Any]], now: float) -> History:
    h = History()
    products, index = cat.products, cat.index
    since = now - HISTORY_DAYS * DAY

    def add(ts: float, key: str, act: int, price: float, kind: str | None, brand: str | None, name: str, src: str) -> None:
        h.events.append(Event(ts, key, act, price, kind, brand))
        if src != "search":
            h.seen_price[key] = price
        h.names[key] = (name, src)

    if buyer:
        with connect() as conn:
            ev = conn.execute("SELECT ts,name,shop_id,props_json FROM events WHERE buyer_id=? AND ts>=? AND +name IN "
                              "('offer_viewed','cart_added','search_performed','rec_hidden') ORDER BY ts DESC LIMIT 300", (buyer, since)).fetchall()
            orders = conn.execute("SELECT shop_id,status,items_json,created_at FROM orders WHERE buyer_id=? ORDER BY created_at DESC LIMIT 50",
                                  (buyer,)).fetchall()
        for r in reversed(ev):
            p = json.loads(r["props_json"] or "{}")
            if r["name"] == "search_performed":
                cap = p.get("max_price")
                text = str(p.get("query", ""))
                wanted = kinds_in(text) or ({g: 1.0} if (g := cat.guess(text)) else {})
                for kind in sorted(wanted, key=lambda k: wanted[k]):   # the main one is the latest
                    # a search is an interest in a type, not in a product; the limit also tells the price level
                    add(r["ts"], f"search|{kind}", VIEW, float(cap) * .75 if cap else 0.0, kind, None, kind_info(kind).title, "search")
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
            add(r["ts"], key, CART if r["name"] == "cart_added" else VIEW, float(p.get("price") or q.price), q.kind, q.brand,
                q.best["name"], "cart" if r["name"] == "cart_added" else "view")
        for o in reversed(orders):
            for it in json.loads(o["items_json"]):
                known = index.get((o["shop_id"], it["offer_id"]))
                sort = products[known].kind if known else kind_of(it["name"])
                key = known or product_key(it["name"], sort)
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
    for x in ext:
        seen = kind_of(x["name"]) or cat.guess(x["name"])
        words = re.findall(r"[0-9a-zа-я]+", x["name"].lower())
        if seen:
            key = product_key(x["name"], seen)
            add(min(float(x["ts"]), now), key, VIEW, float(x["price"]), seen, next((b for b in words if b in cat.brands), None), x["name"], "ext")
    h.events.sort(key=lambda e: e.ts)
    for e in h.events:
        if e.key in h.bought:
            h.again[e.key] = e.act != BUY
    h.events = [e for e in h.events if e.ts >= since][-MAX_EVENTS:]
    return h


# ---- co-visitation of this site's own visitors
_warm: dict[str, Any] = {"at": 0.0, "links": None, "pop": {}, "cat": {}, "types": {}}
_warm_lock = threading.Lock()


def _learn(whole: Catalog, now: float) -> dict[str, Any]:
    index = whole.index
    since = now - HISTORY_DAYS * DAY
    with connect() as conn:
        rows = conn.execute("SELECT ts,buyer_id,name,shop_id,json_extract(props_json,'$.offer_id') AS oid FROM events "
                            "WHERE name IN ('offer_viewed','cart_added') AND ts>=? AND buyer_id IS NOT NULL ORDER BY ts", (since,)).fetchall()
        paid = conn.execute("SELECT created_at,buyer_id,shop_id,items_json FROM orders WHERE status='paid' AND created_at>=?", (since,)).fetchall()
    per: dict[str, list[tuple[float, Any, int]]] = defaultdict(list)
    for r in rows:
        if not r["buyer_id"].startswith(_NOT_PEOPLE) and (k := index.get((r["shop_id"], str(r["oid"])))):
            per[r["buyer_id"]].append((r["ts"], k, CART if r["name"] == "cart_added" else VIEW))
    for r in paid:
        if r["buyer_id"] in per:         # an order without a single page event is an automated one
            per[r["buyer_id"]] += [(r["created_at"], k, BUY) for it in json.loads(r["items_json"])
                                   if (k := index.get((r["shop_id"], it["offer_id"])))]
    people = [sorted(v, key=lambda e: e[0]) for v in per.values()]
    if sum(len({e[1] for e in v}) > 1 for v in people) < MIN_BUYERS:
        return {"links": None, "pop": {}, "cat": {}, "types": {}}
    pop, links = covisit.build(people, now)
    groups: dict[str | None, dict[str, float]] = defaultdict(dict)
    for k, v in pop.items():
        groups[whole.products[k].kind][k] = v
    inside: dict[str, float] = {}
    for g in groups.values():
        inside |= _ranks(g)
    return {"links": links, "pop": _ranks(pop), "cat": inside, "types": covisit.type_links(people, lambda k: whole.products[k].kind)}


def _relearn(whole: Catalog, now: float) -> None:
    t = time.perf_counter()
    try:
        _warm.update(_learn(whole, now) | {"took": time.perf_counter() - t})
    finally:
        _warm["busy"] = False


def warm(whole: Catalog, now: float) -> dict[str, Any]:
    """Links between products from real visitors, rebuilt every 10 minutes. None until there are enough people: with a handful
    of visitors such links are coincidences, and the ranker was trained to work without them.
    → links, pop: popularity rank in the whole catalog, cat: the same inside the type, types: links between types"""
    with _warm_lock:
        if now - _warm["at"] > 600 and not _warm.get("busy"):
            first = not _warm["at"]
            _warm.update(at=now, busy=True)
            if first or _warm.get("took", 0.0) < .2:
                _relearn(whole, now)
            else:                        # a big shop: answer from the previous statistics meanwhile
                threading.Thread(target=_relearn, args=(whole, now), daemon=True).start()
        return dict(_warm)


def _ranks(values: dict[str, float]) -> dict[str, float]:
    order = sorted(values, key=lambda k: -values[k])
    return {k: 1 - n / len(order) for n, k in enumerate(order)}


# ---- filters
class _Filter:
    def __init__(self, h: History, products: dict[str, Product], cart: set[str], now: float) -> None:
        self.h, self.products, self.cart, self.now = h, products, cart, now
        self.had = {e.cat for e in h.events} | {products[c].kind for c in cart}
        self.fit = next((m.group(0) for e in reversed(h.events) if (m := _FIT.search(h.names[e.key][0].lower()))), None)
        paid_at: dict[str, float] = {}
        for x, (t, _) in h.paid.items():
            paid_at[kind_info(x).group] = max(t, paid_at.get(kind_info(x).group, 0.0))
        self.renewed = {g for e in h.events if e.cat and e.act != BUY and e.ts > paid_at.get(g := kind_info(e.cat).group, math.inf)}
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
        k, own = kind_info(kind), h.paid.get(kind)
        same = [(t, kind_info(x)) for x, (t, _) in h.paid.items() if kind_info(x).group == k.group]
        if k.group in self.renewed or kind.startswith("cat:"):
            pass                                  # the buyer is choosing it again; or a type we know nothing about: hide only the product itself
        elif k.consumable:
            if own and self.now - own[0] < RESTOCK_DAYS * DAY:
                return False
        elif own and not k.life_days:
            return False
        elif any(self.now - t < (x.life_days or 10 ** 6) * DAY for t, x in same):
            return False                          # this sort of thing is bought already and is not worn out yet
        cap = h.caps.get(kind) or min((c for x, c in h.caps.items() if kind_info(x).group == k.group), default=None)   # the same need, the same budget
        if cap and p.price > cap:
            return False
        fit = _FIT.search(p.best["name"].lower())
        if fit and self.fit and fit.group(0) != self.fit:
            return False
        if kind in REQUIRES and REQUIRES[kind][0] not in self.had:
            return False
        return kind not in PC_KINDS or self._pc_ok(p)


# ---- answer
def _card(p: Product) -> dict[str, Any]:
    o = offer_public(full_row(p.best))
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
        (e for e in recent if e.cat and kind_info(e.cat).group == kind_info(p.kind or "").group), None)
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


def _candidates(cat: Catalog, h: History, prof: Profile, cv: dict[Any, float] | None, popular: dict[str, float], seen_groups: set[str],
                seen_words: list[tuple[str | None, frozenset[str]]]) -> list[tuple[Product, float]]:
    """Products worth ranking with their likeness to the models already seen. A small type goes in whole; in a big one — the same
    models, the nearest prices, the same brands and what other people chose."""
    out: dict[str, tuple[Product, float]] = {}
    last_price = {e.cat: e.price for e in h.events if e.cat and e.price > 0}
    own = {k for g in seen_groups for k in cat.groups.get(g, ())}
    linked = sorted((k for k, v in prof.trans_max.items() if v >= RELATED and k in cat.by_kind and k not in own), key=lambda k: -prof.trans_max[k])[:8]
    fresh = sorted(own, key=lambda k: (-prof.rank_c.get(k, 0.0), k))
    for k in [*fresh, *linked]:
        words = [w for c, w in seen_words if c == k and w]
        price = last_price.get(k, 0.0)
        rows = []
        for p in cat.by_kind[k]:
            if p.key in prof.item or p.best["available"] == 0:
                continue
            mine = model_words(p.best["name"]) if words else frozenset()
            near = max((len(mine & w) / len(mine | w) for w in words), default=0.0)
            gap = price_gap(p.price, price) - .15 * (p.brand in prof.brand_w)
            rows.append((gap - SAME_MODEL * near, p.key, p, near))
        size = NEAR if k in fresh[:4] else SIDE
        if len(rows) > size:
            rows.sort(key=lambda x: x[:2])
            rows = rows[:size] + sorted((x for x in rows[size:] if x[1] in popular), key=lambda x: -popular[x[1]])[:size]
        out |= {key: (p, near) for _, key, p, near in rows}
    for key in sorted(cv or {}, key=lambda x: -(cv or {})[x])[:200]:
        if key not in out and key not in prof.item and (q := cat.products.get(key)) and q.kind:
            out[key] = (q, 0.0)
    return list(out.values())


def recommend(buyer: str | None, *, shop_id: str | None = None, ext: list[dict[str, Any]] | None = None,
              cart: list[tuple[str, str]] | None = None, focus: tuple[str, str] | None = None, limit: int = NEW) -> dict[str, Any]:
    now = time.time()
    trees, trans, prior = model()
    cat = load(shop_id)
    products, index = cat.products, cat.index
    h = _history(buyer, cat, ext or [], now)
    in_cart = {k for c in cart or [] if (k := index.get(c))}
    for k in in_cart:                             # the cart lives in the browser: the page tells what is in it right now
        q = products[k]
        if not any(e.key == k and e.act == CART for e in h.events):
            h.events.append(Event(now, k, CART, q.price, q.kind, q.brand))
            h.names[k] = (q.best["name"], "cart")
    if focus and (k := index.get(focus)):         # the product page: this product is what the buyer looks at now
        q = products[k]
        h.events = [e for e in h.events if e.key != k] + [Event(now, k, VIEW, q.price, q.kind, q.brand)]
        h.names[k] = (q.best["name"], "view")
    if not h.events:
        return {"again": [], "for_you": [], "deals": _deals(products, limit), "history": 0, "learned": False}

    stat = warm(load(None) if shop_id else cat, now)
    links, pop_all, pop_cat, types = stat["links"], stat["pop"], stat["cat"], stat["types"]
    if types:                                     # what this site's own buyers move between outweighs the borrowed links
        trans = trans | {a: trans.get(a, {}) | b for a, b in types.items()}
    prof = Profile(h.events, now, trans, {e.key: products[e.key].pct for e in h.events if e.key in products})
    cv = covisit.score(links, prof.order_i) if links else None
    cv_max = max(cv.values(), default=0.0) if cv else 0.0
    flt = _Filter(h, products, in_cart, now)
    seen_words = [(e.cat, model_words(h.names[e.key][0])) for e in h.events[-10:] if h.names[e.key][1] != "search"]
    ranked = []
    seen_groups = {kind_info(c).group for c in prof.cat_w}     # a robot vacuum and a cordless one answer the same need
    for p, near in _candidates(cat, h, prof, cv, pop_cat, seen_groups, seen_words):
        if not flt.ok(p):
            continue
        assert p.kind
        row = vector(prof, Item(p.key, p.kind, p.brand, p.price, p.pct), cv, cv_max,
                     pop_cat.get(p.key, 0.0) if links else NAN, pop_all.get(p.key, 0.0) if links else NAN, prior.get(p.kind, .6))
        ranked.append((trees.score(row) + SAME_MODEL * near, p))
    ranked.sort(key=lambda x: (-x[0], x[1].price, x[1].key))
    chosen: list[tuple[float, Product]] = []
    per_group: dict[str, int] = defaultdict(int)
    # first the variety: one product of each accompanying type; places left empty go to the type the buyer is choosing
    for fill in (False, True):
        for s, p in ranked:
            grp = kind_info(p.kind or "").group
            if len(chosen) >= limit:
                break
            if p.kind in PC_KINDS and not flt._pc_ok(p):
                continue
            if fill:
                if grp not in seen_groups or any(p is q for _, q in chosen):
                    continue
            elif per_group[grp] >= (OWN if grp in seen_groups else OTHER):
                continue
            per_group[grp] += 1
            if p.kind in PC_KINDS and p.kind not in flt.build:
                flt.build[p.kind] = pc._offer(p.best)         # the next parts must also fit the one just recommended
            chosen.append((s, p))
    for_you = [_card(p) | {"score": round(s, 3), "reason": _reason(p, h, prof, trans, links)} for s, p in chosen]

    again: list[dict[str, Any]] = []
    for k in prof.order_i:
        q2 = products.get(k)
        if not q2 or (k in h.bought and not h.again.get(k)) or (focus and index.get(focus) == k) or not flt.ok(q2):
            continue
        if len(again) >= 3 * AGAIN:
            break
        c = _card(q2)
        was = h.seen_price.get(k)
        if was and was - q2.price >= 1:
            c["cheaper_by"] = round(was - q2.price)
        again.append(c | {"reason": {"code": "seen_" + h.names[k][1]}, "w": prof.item[k][1]})
    again.sort(key=lambda c: -bool(c.pop("w")))           # left in the cart first, then the latest viewed
    return {"again": again[:AGAIN], "for_you": for_you, "deals": [] if for_you or again else _deals({k: p for k, p in products.items() if k not in in_cart | h.hidden | h.bought | h.returned}, limit),
            "history": len(prof.item), "learned": bool(links)}


def _deals(products: dict[str, Product], limit: int) -> list[dict[str, Any]]:
    """Nothing is known about the visitor: not a guess about taste, just real discounts from the shops' feeds."""
    rows = [(1 - float(p.best["price"]) / float(p.best["oldprice"]), p) for p in products.values()
            if p.kind and p.best["available"] == 1 and p.best["oldprice"] and float(p.best["oldprice"]) > float(p.best["price"])]
    out, groups = [], set()
    for _, p in sorted(rows, key=lambda x: (-x[0], x[1].key)):
        g = kind_info(p.kind or "").group
        if g not in groups:
            groups.add(g)
            out.append(_card(p) | {"reason": {"code": "discount"}})
    return out[:min(limit, 4)]
