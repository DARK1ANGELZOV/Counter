"""Item-to-item co-visitation (the strongest single signal in our benchmark): what the same people look at and buy together.

Pure function over histories; bench/recs/models.py builds its statistics with this very code.
"""
from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

DAY = 86400.0
ACT = (1.0, 3.0, 5.0)          # view, cart, purchase
Links = dict[Any, list[tuple[Any, float]]]


def build(histories: Iterable[Sequence[tuple[float, Any, int]]], now: float) -> tuple[dict[Any, float], Links]:
    """histories: per person, (time, product, action) sorted by time → popularity (30-day half-life) and links."""
    pop: dict[Any, float] = defaultdict(float)
    cv: dict[Any, dict[Any, float]] = defaultdict(lambda: defaultdict(float))
    for h in histories:
        best: dict[Any, tuple[float, int]] = {}
        for t, i, w in h:
            pop[i] += ACT[w] * .5 ** ((now - t) / (30 * DAY))
        for t, i, w in h[-40:]:
            b = best.get(i)
            best[i] = (t, w) if b is None else (max(t, b[0]), max(w, b[1]))
        it = sorted(best.items(), key=lambda x: x[1][0])
        for a, (i, (ti, wi)) in enumerate(it):
            for j, (tj, wj) in it[a + 1:]:
                if tj - ti > 14 * DAY:
                    continue
                dec = .5 ** ((tj - ti) / (2 * DAY)) / math.log2(1 + len(it))   # near in time counts more, endless sessions less
                cv[i][j] += dec * ACT[wj]
                cv[j][i] += .7 * dec * ACT[wi]
    links = {i: sorted(((j, v / (pop[j] + 20) ** .3) for j, v in r.items()), key=lambda x: -x[1])[:60] for i, r in cv.items()}
    return pop, links


def score(links: Mapping[Any, Sequence[tuple[Any, float]]], recent: Sequence[Any]) -> dict[Any, float]:
    """recent: distinct products, newest first."""
    out: dict[Any, float] = defaultdict(float)
    for n, i in enumerate(recent[:20]):
        for j, v in links.get(i, ()):
            out[j] += v * .8 ** n
    return out


def type_links(histories: Iterable[Sequence[tuple[float, Any, int]]], kind: Callable[[Any], str | None]) -> dict[str, dict[str, float]]:
    """Which types the same people look at and buy within two weeks. The scale is that of the links in model.json: the training
    statistics (bench/recs/models.py) are built by this very function."""
    together: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    people: dict[str, int] = defaultdict(int)
    for h in histories:
        best: dict[Any, tuple[float, int]] = {}
        for t, i, w in h:
            b = best.pop(i, None)
            best[i] = (t, max(w, b[1] if b else 0))
        it = [(k, t, w) for i, (t, w) in list(best.items())[-40:] if (k := kind(i))]
        for a, (ka, ta, wa) in enumerate(it):
            for kb, tb, wb in it[a + 1:]:
                if ka != kb and tb - ta <= 14 * DAY:
                    together[ka][kb] += ACT[wb]
                    together[kb][ka] += ACT[wa]
        for k in {k for k, _, _ in it}:
            people[k] += 1
    total = sum(people.values())
    return {a: {b: v / (people[a] + 15) * (total / (people[b] + 50)) ** .3 for b, v in r.items()} for a, r in together.items()}
