"""Statistics and metrics shared by the benchmark scripts. Run from the data folder (see README.md)."""

import sys
from pathlib import Path

sys.path[:0] = ["lib", str(Path(__file__).resolve().parents[2])]
import os
import pickle
import time
from collections import Counter, defaultdict

import numpy as np

from app.recs import covisit

D = pickle.load(open(os.environ.get("RECS_DATA", "d.pkl"), "rb"))
N = D["n"]
CAT = D["cat"]
BR = D["brand"]
H = D["hist"]


class Stats:
    """everything learned from events before T"""

    def __init__(s, T):
        s.T = T
        cb = Counter()
        price = {}
        s.users = []
        past = [[e for e in h if e[0] < T] for h in H.values()]
        past = [h for h in past if h]
        for h in past:
            best = {}
            for t, i, w, p in h:
                price[i] = p
                b = best.pop(i, None)
                best[i] = (t, max(w, b[1] if b else 0))
            it = list(best.items())[-40:]
            s.users.append([i for i, _ in it])
            for c in {CAT[i] for i, _ in it}:
                cb[c] += 1
        s.pop, s.cv = covisit.build([[(t, i, w) for t, i, w, _ in h] for h in past], T)
        s.price = price
        s.top = [i for i, _ in sorted(s.pop.items(), key=lambda x: -x[1])]
        s.cb = cb
        s.ct = covisit.type_links([[(t, i, w) for t, i, w, _ in h] for h in past], lambda i: CAT[i])
        s.bycat = defaultdict(list)
        for i in s.top:
            s.bycat[CAT[i]].append(i)


def evaluate(name, rank, te, ks=(5, 10)):
    r = defaultdict(list)
    t = time.time()
    for q in te:
        seen = {e[1] for e in q[1]}
        buy = {i for i, g in q[2].items() if g == 3}
        L = list(rank(q))
        for sname, tg, ex in (("all", buy, False), ("new", buy - seen, True)):
            if not tg:
                continue
            l = [x for x in L if x not in seen] if ex else L
            for k in ks:
                r[f"{sname}@{k}"].append(len(tg & set(l[:k])) / min(k, len(tg)))
            r[sname + "_mrr"].append(next((1 / (n + 1) for n, x in enumerate(l[:20]) if x in tg), 0))
    ms = (time.time() - t) / len(te) * 1000
    print(f"{name:26s}" + "  ".join(f"{k} {np.mean(v):.3f}" for k, v in r.items()) + f"  | {ms:.1f} ms", flush=True)
    return r


def recent(q):
    out = []
    for e in reversed(q[1]):
        if e[1] not in out:
            out.append(e[1])
    return out


def covis(S, q):
    return covisit.score(S.cv, recent(q))
