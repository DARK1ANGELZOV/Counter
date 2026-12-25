"""History + interests → a short ranked list of concrete offers. Deterministic; every reason points to its evidence.

  1. signals   interests, complements of past purchases, consumables to restock, worn-out items, missing PC parts
  2. filters   in stock, price cap, not already owned, not disliked, requires/compatibility
  3. score     relevance .45 · specs .25 · price tier .15 · offer .10 · brand .05  (within one product type where relevant)
  4. output    one product per group, the best shop for it, checks, reasons, and what was rejected and why
"""
from __future__ import annotations

import re
import time
from datetime import date
from decimal import Decimal
from statistics import mean
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.catalog import pc, specs
from labs.recommender.catalog import Catalog, product_key
from labs.recommender.interpret import Ask, interpret
from labs.recommender.taxonomy import COMPLEMENTS, INTERESTS, KINDS, PC_KINDS, REQUIRES, Want, kind_of

WEIGHTS = {"relevance": .45, "specs": .25, "price": .15, "offer": .10, "brand": .05}
RESTOCK_DAYS = 60        # a consumable bought more recently is not offered again
BIG_STEP = 3             # dearer than N× the largest past purchase → an unusually big spend for this buyer
STALE_HOURS = 48         # an older catalog import is flagged in the answer


class Purchase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=2, max_length=200)
    price: Decimal | None = Field(default=None, gt=0)
    date: date
    returned: bool = False


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str
    title: str = ""
    purchases: list[Purchase] = Field(default_factory=list, max_length=200)
    interests: list[str] = Field(default_factory=list, max_length=20)
    max_price: Decimal | None = Field(default=None, gt=0)      # per item
    dislikes: list[str] = Field(default_factory=list, max_length=20)   # words in the name or the brand
    fit: str | None = Field(default=None, pattern="^(мужские|женские)$")


def _rub(v: Decimal) -> str:
    return f"{v:,.0f}".replace(",", " ") + " ₽"


def _pct(values: list[Decimal], v: Decimal) -> float:
    """Position of a price inside its type: 0 — cheapest, 1 — dearest, .5 when there is nothing to compare."""
    lo, hi = min(values), max(values)
    return .5 if lo == hi else min(1.0, max(0.0, float((v - lo) / (hi - lo))))


def _value(o: dict[str, Any], param: str) -> float | None:
    raw = next((v for k, v in o["params"].items() if k.lower() == param.lower()), None)
    if raw is None:
        return None
    return pc._gb(raw) if o["is_pc"] and re.search(r"[гт]б", str(raw), re.I) else specs.number(raw)


def _norm(peers: list[dict[str, Any]], o: dict[str, Any], param: str, d: int) -> float | None:
    vals = [x for p in peers if (x := _value(p, param)) is not None]
    v = _value(o, param)
    if v is None or len(set(vals)) < 2:
        return None
    pos = (v - min(vals)) / (max(vals) - min(vals))
    return pos if d > 0 else 1 - pos


class _Run:
    def __init__(self, profile: Profile, offers: list[dict[str, Any]], today: date, intent: dict[str, Any]) -> None:
        self.p, self.offers, self.today = profile, offers, today
        self.by_kind: dict[str, list[dict[str, Any]]] = {}
        for o in offers:
            if o["kind"]:
                self.by_kind.setdefault(o["kind"], []).append(o)
        self.kept = [x for x in profile.purchases if not x.returned and x.date <= today]
        self.owned: dict[str, Purchase] = {}                   # kind → the latest purchase
        for x in sorted(self.kept, key=lambda x: x.date):
            if k := kind_of(x.name):
                self.owned[k] = x
        self.returned = {product_key(x.name, kind_of(x.name)) for x in profile.purchases if x.returned}
        self.intent = intent
        self.signals: dict[str, list[dict[str, Any]]] = {}
        self.rejected: dict[tuple[str, str], str] = {}
        self.notes: list[str] = []
        self.build = self._owned_build()
        self.fit = profile.fit or next((m.group(0) for x in reversed(self.kept)
                                        if (m := re.search(r"мужские|женские", x.name.lower()))), None)

    # ---- 1. signals
    def _add(self, kind: str, weight: float, source: str, text: str) -> None:
        self.signals.setdefault(kind, []).append({"weight": round(weight, 3), "source": source, "text": text})

    def _age(self, x: Purchase) -> int:
        return (self.today - x.date).days

    def _due(self, kind: str) -> bool:
        life, x = KINDS[kind].life_days, self.owned.get(kind)
        return bool(x and life and self._age(x) >= life)

    def collect(self) -> None:
        for i, src in self.intent["interests"].items():
            for kind, w in INTERESTS[i].kinds.items():
                guess = src["how"] == "модель"                 # a model's reading weighs less than a direct match
                self._add(kind, w * (.8 if guess else 1), "interest",
                          f"интерес «{src['text']}»" + (f" (модель поняла как «{INTERESTS[i].title}»)" if guess else ""))
        for kind, text in self.intent["kinds"].items():
            self._add(kind, 1.0, "interest", f"вы сами назвали: «{text}»")
        for a, b, w, why in COMPLEMENTS:
            if x := self.owned.get(a):
                fresh = max(.4, .5 ** (self._age(x) / 180))    # a recent purchase says more about today's needs
                self._add(b, w * fresh, "history", f"куплено «{x.name}» ({x.date:%d.%m.%Y}): {why}")
        for kind, x in self.owned.items():
            if KINDS[kind].consumable and self._age(x) >= RESTOCK_DAYS:
                self._add(kind, .6, "restock", f"расходник, последняя покупка {x.date:%d.%m.%Y}")
            elif self._due(kind):
                self._add(kind, .8, "replace", f"«{x.name}», покупка от {x.date:%d.%m.%Y}: обычный срок замены прошёл")
        if self.build.keys() & {"cpu", "mb"}:                  # a PC is being assembled: the parts not bought yet
            for kind in PC_KINDS:
                boxed = (pc._p(self.build.get("cpu"), "Кулер в комплекте") or "").lower().startswith("есть")
                if kind not in self.owned and not (kind == "cool" and boxed):
                    self._add(kind, .7, "history", "этой детали нет среди купленных частей компьютера")

    # ---- PC compatibility
    def _owned_build(self) -> dict[str, dict[str, Any]]:
        """Specs of owned parts come from the catalog card of the same product; without a card nothing is assumed."""
        out: dict[str, dict[str, Any]] = {}
        for kind in PC_KINDS:
            if x := self.owned.get(kind):
                key = product_key(x.name, kind)
                card = next((o for o in self.by_kind.get(kind, []) if o["key"] == key), None)
                if card:
                    out[kind] = card
                else:
                    self.notes.append(f"Для «{x.name}» нет карточки с характеристиками: совместимость с этой деталью не проверена.")
        return out

    def _compat(self, o: dict[str, Any]) -> list[dict[str, str]]:
        if not o["is_pc"]:
            return []
        base = {k: v for k, v in self.build.items() if k != o["kind"]}
        before = {c["check"] for c in pc.check(dict(base))}
        return [c for c in pc.check({**base, o["kind"]: o}) if c["check"] not in before or c["status"] == "fail"]

    # ---- 2. filters
    def _reject(self, o: dict[str, Any], why: str) -> None:
        self.rejected[(o["shop_id"], o["offer_id"])] = why

    def allowed(self, kind: str) -> list[dict[str, Any]]:
        out = []
        owned, need = self.owned.get(kind), REQUIRES.get(kind)
        for o in self.by_kind.get(kind, []):
            hay = f"{o['name']} {o['vendor']}".lower()
            fit = re.search(r"мужские|женские", hay)
            compat = self._compat(o)
            bad = next((c for c in compat if c["status"] == "fail"), None)
            if o["available"] == 0:
                self._reject(o, "нет в наличии")
            elif o["key"] in self.returned:
                self._reject(o, "этот товар покупатель уже вернул")
            elif owned and KINDS[kind].consumable and self._age(owned) < RESTOCK_DAYS:
                self._reject(o, f"куплено недавно ({owned.date:%d.%m.%Y})")
            elif owned and not KINDS[kind].consumable and not self._due(kind):
                self._reject(o, f"уже есть: «{owned.name}»")
            elif d := next((d for d in self.p.dislikes if d.lower() in hay), None):
                self._reject(o, f"покупатель просил не предлагать «{d}»")
            elif self.fit and fit and fit.group(0) != self.fit:
                self._reject(o, f"нужны {self.fit}, а это {fit.group(0)}")
            elif kind == "ram" and not self.build.keys() & {"cpu", "mb"}:
                self._reject(o, "неизвестны плата и процессор: нельзя проверить тип памяти")
            elif need and need[0] not in self.owned:
                self._reject(o, need[1])
            elif bad:
                self._reject(o, f"не подходит к вашему ПК — {bad['check'].lower()}: {bad['detail']}")
            elif self.p.max_price is not None and o["price"] > self.p.max_price:
                self._reject(o, f"дороже лимита {_rub(self.p.max_price)}")
            else:
                caution = []
                if o["is_pc"] and not self.build:
                    caution.append("о вашем компьютере нет данных: совместимость не проверена")
                if fit and not self.fit:
                    caution.append(f"модель {fit.group(0)}: в профиле не указано, какие нужны")
                out.append(o | {"compat": compat, "caution": caution})
        return out

    # ---- 3. score
    def _tier(self) -> float | None:
        """The buyer's usual price level: where past purchases sit among today's prices of the same type."""
        pos = [_pct([o["price"] for o in self.by_kind[k]], x.price) for x in self.kept
               if x.price and (k := kind_of(x.name)) and len({o["price"] for o in self.by_kind.get(k, [])}) > 1]
        return mean(pos) if len(pos) >= 2 else None

    def _specs(self, o: dict[str, Any]) -> tuple[float, list[str]]:
        kind, peers = o["kind"], self.by_kind[o["kind"]]
        wants: list[Want] = [w for i in self.intent["interests"] for w in INTERESTS[i].wants.get(kind, ())]
        got, why = [], []
        for w in dict.fromkeys(wants):
            raw = next((v for k, v in o["params"].items() if k.lower() == w.param.lower()), None)
            if w.value:
                hit = bool(raw and re.search(w.value, str(raw), re.I))
                got.append(float(hit))
                if hit:
                    why.append(f"{w.param.lower()}: {raw} — {w.why}")
            elif (n := _norm(peers, o, w.param, w.prefer)) is not None:
                got.append(n)
                if n >= .6:
                    why.append(f"{w.param.lower()}: {raw} — {w.why}")
        if kind == "gpu":
            classes = [c for p in peers if (c := pc.gpu_class(p))]
            mine = pc.gpu_class(o)
            general = [(mine - min(classes)) / (max(classes) - min(classes))] if mine and len(set(classes)) > 1 else []
        else:
            keys = [k for k in o["params"] if k.lower() not in KINDS[kind].no_score]
            dirs = [(k, 1 if o["is_pc"] and k == "Объём" else specs.direction(k)) for k in keys]
            general = [n for k, d in dirs if d and (n := _norm(peers, o, k, d)) is not None]
        g = mean(general) if general else .5
        return (.6 * mean(got) + .4 * g if got else g), why

    def score(self, o: dict[str, Any], tier: float | None) -> dict[str, Any]:
        sig = sorted(self.signals[o["kind"]], key=lambda s: -s["weight"])
        miss = 1.0
        for s in sig:
            miss *= 1 - min(s["weight"], .95)
        relevance = 1 - miss
        group = KINDS[o["kind"]].group
        sibling = next((x for k, x in self.owned.items() if k != o["kind"] and KINDS[k].group == group and not self._due(k)), None)
        if sibling:                                            # e.g. full-size headphones are owned, sport ones are offered
            relevance *= .5
        spec, why = self._specs(o)
        prices = [x["price"] for x in self.by_kind[o["kind"]]]
        price = .5 if tier is None else 1 - abs(_pct(prices, o["price"]) - tier)
        paid = [x.price for x in self.kept if x.price]
        jump = len(paid) >= 3 and o["price"] > BIG_STEP * max(paid)
        if jump:
            price = 0.0
            spec *= .5                                         # better specs do not justify a spend out of the buyer's range
            o["caution"].append(f"намного дороже ваших прежних покупок (самая крупная {_rub(max(paid))})")
        brands = {x.name.lower() for x in self.kept}
        liked = bool(o["vendor"]) and any(re.search(rf"\b{re.escape(o['vendor'].lower())}\b", b) for b in brands)
        parts = {"relevance": relevance, "specs": spec, "price": price, "offer": 1.0 if o["available"] == 1 else .4, "brand": float(liked)}
        reasons = list(dict.fromkeys(s["text"] for s in sig))[:2] + why
        if tier is not None and price >= .75:
            reasons.append("тот же ценовой сегмент, что в прошлых покупках")
        if liked:
            reasons.append(f"вы уже покупали марку {o['vendor']}")
        return {"offer": o, "score": round(sum(WEIGHTS[k] * v for k, v in parts.items()), 4),
                "parts": {k: round(v, 3) for k, v in parts.items()}, "reasons": reasons,
                "sources": sorted({s["source"] for s in sig}), "sibling": sibling.name if sibling else None}

    # ---- 4. output
    def pick(self, kinds: list[str], tier: float | None) -> list[dict[str, Any]]:
        """Candidates of these kinds: one row per product, represented by its best buyable offer."""
        products: dict[str, list[dict[str, Any]]] = {}
        for kind in kinds:
            for o in self.allowed(kind):
                products.setdefault(o["key"], []).append(o)
        rows = []
        for group in products.values():
            group.sort(key=lambda o: (o["available"] != 1, o["total"], o["shop_id"]))   # confirmed stock first, then the full price
            rows.append(self.score(group[0], tier) | {"others": group[1:]})
        return sorted(rows, key=lambda r: (-r["score"], r["offer"]["total"], r["offer"]["key"]))


def _view(r: dict[str, Any], runner_up: dict[str, Any] | None) -> dict[str, Any]:
    o = r["offer"]
    warn = [f"{c['check']}: {c['detail']}" for c in o["compat"] if c["status"] in ("warn", "nodata")]
    warn += o["caution"]
    if o["available"] is None:
        warn.append("наличие магазин ещё должен подтвердить")
    if r["sibling"]:
        warn.append(f"похожая вещь уже есть: «{r['sibling']}»")
    return {"shop_id": o["shop_id"], "offer_id": o["offer_id"], "name": o["name"], "kind": KINDS[o["kind"]].title,
            "shop_name": o["shop_name"], "price": f"{o['price']:.2f}", "total": f"{o['total']:.2f}", "fulfillment": o["fulfillment"],
            "availability": o["availability"], "params": o["params"], "url": o["url"],
            "price_as_of": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(o["updated_at"])),
            "score": r["score"], "score_parts": r["parts"], "sources": r["sources"], "reasons": r["reasons"], "warnings": warn,
            "compatibility": [f"{c['check']}: {c['detail']}" for c in o["compat"] if c["status"] == "ok"],
            "other_shops": [{"shop_name": x["shop_name"], "price": f"{x['price']:.2f}", "total": f"{x['total']:.2f}",
                             "availability": x["availability"]} for x in r["others"]],
            "alternative": {"name": runner_up["offer"]["name"], "shop_name": runner_up["offer"]["shop_name"],
                            "price": f"{runner_up['offer']['price']:.2f}", "score": runner_up["score"]} if runner_up else None}


def recommend(profile: Profile, catalog: Catalog, *, limit: int = 5, today: date | None = None, ask: Ask | None = None) -> dict[str, Any]:
    t0 = time.perf_counter()
    intent = interpret(profile.interests, ask)                 # may wait for a model, so it goes before the prices are read
    offers = catalog.load()                                    # read at request time: price and stock are never cached
    run = _Run(profile, offers, today or date.today(), intent)
    run.collect()
    tier = run._tier()
    chosen: list[tuple[dict[str, Any], dict[str, Any] | None]] = []
    # PC parts one after another: each next part is checked against the owned AND the already chosen ones
    for kind in [k for k in PC_KINDS if k in run.signals]:
        rows = run.pick([kind], tier)
        if rows:
            chosen.append((rows[0], rows[1] if len(rows) > 1 else None))
            if run.build:
                run.build[kind] = rows[0]["offer"]
    groups: dict[str, list[str]] = {}
    for kind in run.signals:
        if kind not in PC_KINDS:
            groups.setdefault(KINDS[kind].group, []).append(kind)
    for kinds in groups.values():
        rows = run.pick(kinds, tier)
        if rows:
            chosen.append((rows[0], rows[1] if len(rows) > 1 else None))
    chosen.sort(key=lambda c: (-c[0]["score"], c[0]["offer"]["total"], c[0]["offer"]["key"]))
    items = [_view(a, b) for a, b in chosen[:max(1, limit)]]

    names = {(o["shop_id"], o["offer_id"]): o for o in offers}
    unrecognised = [x.name for x in profile.purchases if kind_of(x.name) is None]
    if unrecognised:
        run.notes.append("Не распознаны и не учтены покупки: " + ", ".join(unrecognised) + ".")
    if run.intent["unknown"]:
        run.notes.append("Не распознаны интересы: " + ", ".join(run.intent["unknown"]) + ".")
    covered = {KINDS[k].title for k in run.signals if not run.by_kind.get(k)}
    if covered:
        run.notes.append("Подошло бы, но в каталоге этого нет: " + ", ".join(sorted(covered)) + ".")
    if not items:
        run.notes.append("Подходящих товаров нет: лучше ничего не предложить, чем предложить случайное.")
    age_h = (time.time() - min((o["updated_at"] for o in offers), default=time.time())) / 3600
    if age_h > STALE_HOURS:
        run.notes.append(f"Самый старый импорт каталога был {age_h:.0f} ч назад: перед покупкой цену нужно обновить.")
    return {"user_id": profile.user_id, "items": items, "notes": run.notes,
            "understood": {i: v["how"] for i, v in run.intent["interests"].items()},
            "price_tier": None if tier is None else round(tier, 2),
            "rejected": [{"name": names[k]["name"], "shop_name": names[k]["shop_name"], "why": why} for k, why in run.rejected.items()],
            "catalog": {"offers": len(offers), "shops": len({o["shop_id"] for o in offers}),
                        "unclassified": sum(o["kind"] is None for o in offers)},
            "ms": round((time.perf_counter() - t0) * 1000, 1)}
