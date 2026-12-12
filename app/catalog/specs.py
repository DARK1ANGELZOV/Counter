"""Comparison by characteristics (params from the shops' YML feeds) — not only by price.

Numbers are parsed from the feed values («800 Вт», «2.6 Дж», «18 В»). For a known parameter we know whether more
is better (power, impact energy) or less is better (weight, noise); unknown parameters are shown but not scored.
Nothing is invented: a parameter missing in a feed is shown as «нет в данных магазина».
"""
from __future__ import annotations

import re
from typing import Any

# key fragment (lower case) → +1 more is better, -1 less is better
DIRECTION = [("энергия удара", 1), ("мощность", 1), ("напряжение", 1), ("ёмкость", 1), ("емкость", 1), ("обороты", 1),
             ("частота удар", 1), ("время работы", 1), ("ширина скашивания", 1), ("скорость", 1), ("скоростей", 1), ("крутящий момент", 1), ("диаметр сверления", 1), ("вес", -1), ("масса", -1),
             ("шум", -1), ("уровень шума", -1)]
_NUM = re.compile(r"(-?\d+(?:[.,]\d+)?)")


def direction(key: str) -> int:
    k = key.lower()
    return next((d for frag, d in DIRECTION if frag in k), 0)


def number(value: Any) -> float | None:
    m = _NUM.search(str(value))
    return float(m.group(1).replace(",", ".")) if m else None


def compare_specs(offers: list[dict[str, Any]]) -> dict[str, Any]:
    keys: list[str] = []
    for o in offers:
        for k in (o.get("params") or {}):
            if k not in keys:
                keys.append(k)
    rows: list[dict[str, Any]] = []
    wins = {i: 0 for i in range(len(offers))}
    for k in keys:
        vals = [(o.get("params") or {}).get(k) for o in offers]
        d = direction(k)
        nums = [number(v) if v is not None else None for v in vals]
        best: list[int] = []
        known = [(i, n) for i, n in enumerate(nums) if n is not None]
        if d and len(known) >= 2 and len({n for _, n in known}) > 1:
            target = max(n for _, n in known) if d > 0 else min(n for _, n in known)
            best = [i for i, n in known if n == target]
            for i in best:
                wins[i] += 1
        rows.append({"key": k, "values": [v if v is not None else None for v in vals], "better": "more" if d > 0 else
                     "less" if d < 0 else None, "best": best})
    scored = [r for r in rows if r["best"]]
    verdict = None
    if scored:
        top = max(wins.values())
        leaders = [i for i, w in wins.items() if w == top and w > 0]
        if len(leaders) == 1:
            o = offers[leaders[0]]
            diffs = "; ".join(f"{r['key'].lower()} {r['values'][leaders[0]]}" for r in scored if leaders[0] in r["best"])
            verdict = {"index": leaders[0], "offer_id": o["offer_id"], "shop_id": o["shop_id"],
                       "text": f"По характеристикам сильнее «{o['name']}» ({o['shop_name']}): {diffs}."}
        else:
            verdict = {"index": None, "text": "По сравнимым характеристикам предложения равны или выигрывают в разном."}
    return {"rows": rows, "scored_params": len(scored), "verdict": verdict}


# «самый мощный / лёгкий / тихий / долгий…»: buyer's word → parameter fragment and direction (+1 more is better)
CRITERIA = [(r"мощн|сильн|powerful", "мощность", 1), (r"энерги\w* удар|удар", "энергия удара", 1), (r"л[её]гк|light", "вес", -1),
            (r"тих|бесшумн|quiet", "шум", -1), (r"долг\w* работ|автономн|дольше|battery", "время работы", 1),
            (r"[её]мк|capacity", "ёмкость", 1), (r"быстр|скорост|fast", "скорость", 1), (r"широк\w* скаш", "ширина скашивания", 1),
            (r"длинн", "длина", 1), (r"памят|vram", "видеопамять", 1), (r"ядер|многопоточ|cores", "ядер", 1)]


def criterion(text: str) -> tuple[str, int] | None:
    t = text.lower()
    for rx, key, d in CRITERIA:
        if re.search(rx, t):
            return key, d
    return None


def rank(offers: list[dict[str, Any]], key: str, d: int | None = None) -> dict[str, Any]:
    """Order offers by one numeric parameter from the feeds. Offers without the parameter are listed separately:
    they are not ranked, because the shop did not give the value."""
    d = d or direction(key) or 1
    k = key.lower()
    rows: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    for o in offers:
        params = o.get("params") or {}
        pk = next((p for p in params if k in p.lower()), None)
        n = number(params[pk]) if pk else None
        (missing if n is None else rows).append({"offer": o, "param": pk, "value": params.get(pk) if pk else None, "n": n})
    rows.sort(key=lambda r: (-d * r["n"], float(r["offer"].get("total_with_cheapest_fulfillment") or r["offer"]["price"])))
    out = [{"shop_id": r["offer"]["shop_id"], "offer_id": r["offer"]["offer_id"], "name": r["offer"]["name"],
            "shop_name": r["offer"].get("shop_name"), "price": r["offer"]["price"], "param": r["param"], "value": r["value"],
            "availability": r["offer"].get("availability")} for r in rows]
    best = out[0] if out else None
    text = None
    if best:
        text = (f"По параметру «{best['param']}» лучший — «{best['name']}» ({best['shop_name']}): {best['value']}"
                f" ({'больше — лучше' if d > 0 else 'меньше — лучше'}).")
    return {"criterion": key, "better": "more" if d > 0 else "less", "ranking": out, "best": best, "verdict": text,
            "without_value": [{"name": m["offer"]["name"], "shop_name": m["offer"].get("shop_name")} for m in missing]}
