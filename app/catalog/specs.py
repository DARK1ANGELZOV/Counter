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
