"""Features of a (buyer, product) pair. The SAME code runs in training (bench/recs/train.py) and on the site: no train/serve skew.

Everything is relative (shares, ranks, percentiles, ratios), nothing depends on concrete product ids, so a ranker trained on
an open electronics-store dataset can be applied to another catalog. NaN means «unknown» (for example co-visitation in a shop
without traffic): the model was trained with those features switched off half of the time.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

VIEW, CART, BUY = 0, 1, 2
NAN = float("nan")
_ACT = (1.0, 3.0, 5.0)

NAMES = ("item_touches", "item_cart", "item_bought", "item_recency", "item_age_h", "cat_share", "cat_is_last", "cat_recency",
         "cat_bought", "cat_bought_age_d", "brand_share", "brand_in_cat", "price_rel", "price_rel_abs", "price_pct", "price_tier_diff",
         "covis", "covis_log", "trans_max", "trans_sum", "pop_in_cat", "pop", "cat_prior", "n_items", "n_cats",
         "last_price_rel", "last_price_abs", "near_price", "in_range", "cat_cart", "cat_n", "cat_age", "brand_cat_share", "trans_last",
         "cat_streak", "last_act")


@dataclass(frozen=True)
class Event:
    ts: float
    key: Any            # product identity; may be absent from the catalog (seen on another site)
    act: int            # VIEW / CART / BUY
    price: float
    cat: str | None
    brand: str | None


@dataclass(frozen=True)
class Item:
    key: Any
    cat: str | None
    brand: str | None
    price: float
    price_pct: float    # position of the price inside its category of this catalog, 0..1


class Profile:
    """The buyer's history digested once per request."""

    def __init__(self, events: Sequence[Event], now: float, trans: Mapping[str, Mapping[str, float]], tier: Mapping[Any, float] | None = None) -> None:
        self.now = now
        self.item: dict[Any, list[float]] = {}      # touches, cart, bought, last ts
        self.cat_w: dict[str, float] = {}
        self.brand_w: dict[str, float] = {}
        self.cat_buy: dict[str, float] = {}
        self.cat_brand: dict[str, str | None] = {}
        self.cat_price: dict[str, list[float]] = {}
        self.cat_ev: dict[str, list[Event]] = {}    # newest first
        tiers: list[tuple[float, float]] = []
        order_i: list[Any] = []
        order_c: list[str] = []
        for n, e in enumerate(reversed(events)):    # newest first
            w = _ACT[e.act] * .85 ** n
            it = self.item.setdefault(e.key, [0, 0, 0, e.ts])
            it[0] += 1
            it[1] += e.act == CART
            it[2] += e.act == BUY
            if e.key not in order_i:
                order_i.append(e.key)
            if e.brand:
                self.brand_w[e.brand] = self.brand_w.get(e.brand, 0) + w
            if tier is not None and (p := tier.get(e.key)) is not None:
                tiers.append((w, p))
            if e.cat is None:
                continue
            if e.cat not in self.cat_w:
                order_c.append(e.cat)
                self.cat_brand[e.cat] = e.brand
            self.cat_w[e.cat] = self.cat_w.get(e.cat, 0) + w
            self.cat_ev.setdefault(e.cat, []).append(e)
            if e.price > 0:
                p2 = self.cat_price.setdefault(e.cat, [0, 0])
                p2[0] += w
                p2[1] += w * math.log(e.price)
            if e.act == BUY:
                self.cat_buy.setdefault(e.cat, e.ts)
        self.order_i = order_i
        self.rank_i = {k: 1 / (n + 1) for n, k in enumerate(order_i)}
        self.rank_c = {k: 1 / (n + 1) for n, k in enumerate(order_c)}
        self.last_cat = order_c[0] if order_c else None
        self.sum_c = sum(self.cat_w.values()) or 1
        self.sum_b = sum(self.brand_w.values()) or 1
        self.tier = sum(w * p for w, p in tiers) / sum(w for w, _ in tiers) if tiers else None
        self.trans_max: dict[str, float] = {}
        self.trans_sum: dict[str, float] = {}
        for c in order_c:                            # other categories people move to from the ones in the history
            for b, v in trans.get(c, {}).items():
                self.trans_max[b] = max(self.trans_max.get(b, 0), v)
                self.trans_sum[b] = self.trans_sum.get(b, 0) + v * self.cat_w[c] / self.sum_c
        self.known_trans = any(c in trans for c in order_c)
        self.trans_last = trans.get(self.last_cat or "", {})
        self.last_ts = events[-1].ts if events else now
        self.last_act = float(events[-1].act) if events else 0.0
        self.streak = next((n for n, e in enumerate(reversed(events)) if e.cat != self.last_cat), len(events))
        # per type: prices seen (newest first), strongest action, how many products, hours before the last action
        self.cat_seen = {c: ([e.price for e in ev if e.price > 0], float(max(e.act for e in ev)), math.log1p(len({e.key for e in ev})),
                             math.log1p(max(0.0, self.last_ts - ev[0].ts) / 3600)) for c, ev in self.cat_ev.items()}


def vector(p: Profile, x: Item, covis: Mapping[Any, float] | None, covis_max: float, pop_in_cat: float, pop: float,
           cat_prior: float) -> list[float]:
    it, c = p.item.get(x.key), x.cat
    bought = p.cat_buy.get(c) if c else None
    pr = p.cat_price.get(c) if c else None
    rel = math.log(x.price) - pr[1] / pr[0] if pr and x.price > 0 else NAN
    cv = covis.get(x.key, 0.0) if covis is not None else NAN
    prices, act, n_seen, age = p.cat_seen.get(c or "", ((), 0.0, 0.0, NAN))
    last = near = inside = NAN
    if prices and x.price > 0:
        last, near = math.log(x.price / prices[0]), min(abs(math.log(x.price / q)) for q in prices)
        inside = float(min(prices) <= x.price <= max(prices))
    ev = p.cat_ev.get(c or "", ())
    return [
        math.log1p(it[0]) if it else 0.0, min(it[1], 3) if it else 0.0, min(it[2], 3) if it else 0.0, p.rank_i.get(x.key, 0.0),
        math.log1p(max(0.0, p.now - it[3]) / 3600) if it else NAN,
        p.cat_w.get(c, 0.0) / p.sum_c if c else 0.0, float(c is not None and c == p.last_cat), p.rank_c.get(c, 0.0) if c else 0.0,
        float(bought is not None), math.log1p(max(0.0, p.now - bought) / 86400) if bought is not None else NAN,
        p.brand_w.get(x.brand, 0.0) / p.sum_b if x.brand else 0.0,
        float(bool(x.brand) and c is not None and p.cat_brand.get(c) == x.brand),
        rel, abs(rel), x.price_pct, x.price_pct - p.tier if p.tier is not None else NAN,
        cv / covis_max if covis is not None and covis_max > 0 else cv, math.log1p(cv) if covis is not None else NAN,
        p.trans_max.get(c or "", 0.0) if p.known_trans else NAN, p.trans_sum.get(c or "", 0.0) if p.known_trans else NAN,
        pop_in_cat, pop, cat_prior, math.log1p(len(p.item)), math.log1p(len(p.cat_w)),
        last, abs(last), near, inside, act, n_seen, age, sum(e.brand == x.brand for e in ev) / len(ev) if ev and x.brand else 0.0,
        p.trans_last.get(c or "", 0.0) if p.known_trans else NAN, math.log1p(p.streak), p.last_act,
    ]


class Trees:
    """Gradient-boosted trees exported from LightGBM to plain JSON; evaluated without any ML dependency."""

    def __init__(self, data: Mapping[str, Any]) -> None:
        if tuple(data["features"]) != NAMES:
            raise ValueError("ranker was trained with other features")
        self.trees = data["trees"]

    def score(self, v: Sequence[float]) -> float:
        out = 0.0
        for feat, thr, left, right, nan_left, leaf in self.trees:
            n = 0
            while n >= 0:
                x = v[feat[n]]
                if x != x:
                    n = left[n] if nan_left[n] else right[n]
                else:
                    n = left[n] if x <= thr[n] else right[n]
            out += leaf[~n]
        return out
