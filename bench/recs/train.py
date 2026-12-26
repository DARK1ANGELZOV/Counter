"""Train and compare the ranker on real purchases (see bench/recs/README.md). Needs numpy, pandas, lightgbm; run from the data folder."""

import json
import math
import os
import random
import sys
import time
from collections import defaultdict
from multiprocessing import Pool
from pathlib import Path

sys.path[:0] = ["lib", str(Path(__file__).resolve().parents[2]), str(Path(__file__).parent), "."]
import numpy as np
from models import BR, CAT, D, Stats, covis, recent

from app.recs.features import NAMES, NAN, Event, Item, Profile, Trees, vector

_c = {}


def stats(T):
    if T not in _c:
        s = Stats(T)
        s.pct = {}
        s.pp = {}
        s.pc = {}
        for c, ids in s.bycat.items():
            o = sorted(ids, key=lambda i: s.price[i])
            m = max(1, len(o) - 1)
            for n, i in enumerate(o):
                s.pct[i] = n / m if len(o) > 1 else 0.5
            for n, i in enumerate(ids):
                s.pc[i] = 1 - n / len(ids)
        for n, i in enumerate(s.top):
            s.pp[i] = 1 - n / len(s.top)
        cat = defaultdict(float)
        for i in s.top:
            cat[CAT[i]] += s.pop[i]
        m = max(cat.values())
        s.prior = {c: math.log1p(v) / math.log1p(m) for c, v in cat.items()}
        _c[T] = s
    return _c[T]


def full(S, q):
    r = recent(q)
    c = covis(S, q)
    out = dict.fromkeys(r)
    out.update(dict.fromkeys(i for i, _ in sorted(c.items(), key=lambda x: -x[1])[:60]))
    for k in dict.fromkeys(CAT[i] for i in r[:4]):
        out.update(dict.fromkeys(S.bycat[k][:25]))
    for k, _ in sorted(((b, v) for i in r[:3] for b, v in S.ct.get(CAT[i], {}).items()), key=lambda x: -x[1])[:5]:
        out.update(dict.fromkeys(S.bycat[k][:3]))
    out.update(dict.fromkeys(S.top[:10]))
    return list(out), c


def small(S, q, seed):
    """a small shop of ~120 products in ~25 categories; part of what the buyer saw is not sold there"""
    R = random.Random(seed)
    r = recent(q)
    tgt = [i for i in q[2] if i in S.price]
    cats = {CAT[i] for i in r[:6]} | {CAT[i] for i in tgt}
    pool = S.top[:6000]
    while len(cats) < 25:
        cats.add(CAT[R.choice(pool)])
    out = set(tgt) | {i for i in r if i in S.price and R.random() < 0.5}
    for k in cats:
        ids = S.bycat[k][:60]
        out |= set(R.sample(ids, min(5, len(ids))))
    out = sorted(out)
    R.shuffle(out)
    return out


SITE = (8, 7, 6, 6, 5, 4, 3, 3, 3, 2, 2, 2) + (2,) * 8 + (1,) * 12  # sizes of the 32 product types on the live site, 79 products


def site(S, q, seed):
    """a shop with the type sizes of the live catalog; the bought product takes a place of its type, no extra place is added"""
    R = random.Random(seed)
    tgt = [i for i in q[2] if i in S.price]
    cats = sorted({CAT[i] for i in recent(q)[:6]} | {CAT[i] for i in tgt})
    pool = S.top[:6000]
    while len(cats) < len(SITE):
        c = CAT[R.choice(pool)]
        if c not in cats:
            cats.append(c)
    R.shuffle(cats)
    out = set()
    for c, n in zip(cats, R.sample(SITE, len(SITE)), strict=False):
        t = [i for i in tgt if CAT[i] == c]
        rest = [i for i in S.bycat[c][:60] if i not in t]
        out |= set(t) | set(R.sample(rest, max(0, min(len(rest), n - len(t)))))
    out = sorted(out)
    R.shuffle(out)
    return out


SHOPS = {"full": lambda S, q, n: full(S, q)[0], "small": small, "site": site}


def shelf(q, order, cand, trans, n=10, own=8, other=2, related=0.15):
    """what the site really shows: up to `own` products of a type in the history, `other` of a linked type, nothing unrelated"""
    had, cnt, out = {CAT[e[1]] for e in q[1]}, defaultdict(int), []
    for k in order:
        c = CAT[cand[k]]
        if (c not in had and not trans[k] >= related) or cnt[c] >= (own if c in had else other):
            continue
        cnt[c] += 1
        out.append(cand[k])
    return out[:n]


def feats(S, q, cand, cold, shop):
    now = q[1][-1][0] + 60
    ev = [Event(t, i, w, p, CAT[i], BR[i]) for t, i, w, p in q[1]]
    p = Profile(ev, now, S.ct, S.pct)
    cv = None if cold else covis(S, q)
    mx = max(cv.values(), default=0) if cv is not None else 0
    pct = S.pct
    if shop:
        by = defaultdict(list)
        for i in cand:
            by[CAT[i]].append(S.price.get(i, 1))
        pct = {}
        for i in cand:
            l = by[CAT[i]]
            lo, hi = min(l), max(l)
            pct[i] = 0.5 if hi == lo else (S.price.get(i, 1) - lo) / (hi - lo)
    return [
        vector(
            p,
            Item(i, CAT[i], BR[i], S.price.get(i, 1.0), pct.get(i, 0.5)),
            cv,
            mx,
            NAN if cold else S.pc.get(i, 0.0),
            NAN if cold else S.pp.get(i, 0.0),
            S.prior.get(CAT[i], 0.0),
        )
        for i in cand
    ]


def job(a):
    T, q, n, train = a
    S = stats(T)
    out = []
    for mode in SHOPS if not train else (("full", "small", "site")[n % 3],):
        cand = SHOPS[mode](S, q, n)
        seen = {e[1] for e in q[1]}
        cand = [i for i in cand if i not in seen]  # already seen products live on their own shelf
        X = feats(S, q, cand, mode != "full", mode != "full")
        y = [q[2].get(i, 0) for i in cand]
        if train:
            neg = [k for k, v in enumerate(y) if not v]
            random.Random(n).shuffle(neg)
            keep = [k for k, v in enumerate(y) if v] + neg[:70]
            random.Random(-n).shuffle(
                keep
            )  # positives must not come first: ties would inflate NDCG and stop the training
            if not any(y):
                return None
            X = [X[k] for k in keep]
            y = [y[k] for k in keep]
            cand = []
        out.append((mode, cand, np.array(X, np.float32), y))
    return out


def export(b, path, extra):
    trees = []
    for t in b.dump_model()["tree_info"]:
        F, TH, L, R, NL, LF = [], [], [], [], [], []

        def walk(n):
            if "leaf_value" in n:
                LF.append(round(n["leaf_value"], 5))
                return ~(len(LF) - 1)
            k = len(F)
            F.append(n["split_feature"])
            TH.append(float(f"{n['threshold']:.6g}"))
            L.append(0)
            R.append(0)
            NL.append(int(n["default_left"] if n["missing_type"] == "NaN" else 0 <= n["threshold"]))
            L[k] = walk(n["left_child"])
            R[k] = walk(n["right_child"])
            return k

        walk(t["tree_structure"])
        trees.append([F, TH, L, R, NL, LF])
    Path(path).write_text(
        json.dumps({"features": NAMES, **extra, "trees": trees}, separators=(",", ":")), encoding="utf-8"
    )


if __name__ == "__main__":
    import lightgbm as lgb

    ROUNDS, OUT, FINAL = int(sys.argv[1]), sys.argv[2], sys.argv[3:] == ["test"]
    t0 = time.time()
    T1, T2 = D["T1"], D["T2"]

    def bought(q):
        return {i for i, g in q[2].items() if g == 3} - {e[1] for e in q[1]}

    new = [q for q in D["tr"] if q[3] < 3 and set(q[2]) - {e[1] for e in q[1]}]
    buy = [q for q in new if 3 in q[2].values()]
    rest = [q for q in new if 3 not in q[2].values()]
    random.Random(1).shuffle(rest)
    tr = buy * 3 + rest[:21000]
    # without «test» the February buyers stay closed: 3 folds by buyer inside January
    te = [q for q in D["te"] if bought(q)] if FINAL else [q for q in buy if bought(q)]
    # `new` keeps the order of three shops in a row (n % 3), so shuffle who gets which
    random.Random(2).shuffle(tr)
    with Pool(4) as pool:
        A = pool.map(job, [(T1, q, n, True) for n, q in enumerate(tr)], 200)
        B = pool.map(job, [(T2 if FINAL else T1, q, 10**6 + n, False) for n, q in enumerate(te)], 50)
    A = [(int(q[0]) % 3, x[0]) for q, x in zip(tr, A, strict=False) if x]
    print("features", round(time.time() - t0), "s", len(A), "test", len(te), flush=True)

    def fit(rows):
        ds = lgb.Dataset(
            np.vstack([r[2] for r in rows]),
            np.concatenate([r[3] for r in rows]),
            group=[len(r[3]) for r in rows],
            feature_name=list(NAMES),
        )
        prm = dict(
            objective="lambdarank",
            label_gain=[0, 1, 3, 8],
            learning_rate=0.05,
            num_leaves=15,
            min_data_in_leaf=200,
            feature_fraction=0.7,
            bagging_fraction=0.8,
            bagging_freq=1,
            lambda_l2=5,
            lambdarank_truncation_level=15,
            verbosity=-1,
            num_threads=6,
            seed=7,
        )
        return lgb.train(prm, ds, ROUNDS)

    if FINAL:
        b = fit([r for _, r in A])
        M = dict.fromkeys(range(3), b)
    else:
        M = {k: fit([r for g, r in A if g != k]) for k in range(3)}
        b = M[0]
    print("fit", round(time.time() - t0), "s", flush=True)
    S = stats(T2 if FINAL else T1)
    tm = NAMES.index("trans_max")
    KS = (5, 8, 10, 12)
    res = {}

    def hit(q, got, k):
        g = bought(q)
        return len(g & set(got[:k])) / min(k, len(g))

    for m, mode in enumerate(SHOPS):
        R = defaultdict(list)
        for q, x in zip(te, B, strict=False):
            cand, X = x[m][1], x[m][2]
            o = np.argsort(-M[int(q[0]) % 3].predict(X), kind="stable")
            pr = S.price.get(recent(q)[0], 1)
            cat = CAT[recent(q)[0]]
            R["candidate order (full) / random"].append(cand)
            R["same type, nearest price"].append(
                sorted(cand, key=lambda i: (CAT[i] != cat, abs(math.log(max(S.price.get(i, 1), 0.01) / max(pr, 0.01)))))
            )
            R["model"].append([cand[k] for k in o])
            R["model + old shelf 3+1"].append(shelf(q, o, cand, X[:, tm], 12, 3, 1))
            R["model + shelf"].append(shelf(q, o, cand, X[:, tm], 12))
        print("==", mode, "products", round(np.mean([len(x[m][1]) for x in B]), 1))
        for name, lists in R.items():
            v = np.array([[hit(q, got, k) for k in KS] for q, got in zip(te, lists, strict=False)])
            g = np.random.default_rng(0)
            who = defaultdict(list)
            for n, q in enumerate(te):
                who[q[0]].append(n)
            w = list(who.values())
            bs = [v[np.concatenate([w[i] for i in g.integers(0, len(w), len(w))]), 2].mean() for _ in range(500)]
            print(f"  {name:32s}", dict(zip(KS, v.mean(0).round(3).tolist(), strict=False)), "@10 95%", np.percentile(bs, [2.5, 97.5]).round(3).tolist())
    gain = b.feature_importance("gain")
    print(sorted(zip((gain / gain.sum()).round(3).tolist(), NAMES, strict=False), reverse=True)[:14])
    if FINAL:
        export(b, OUT, {})
        X = B[0][1][2]
        T = Trees(json.loads(Path(OUT).read_text()))
        print("export max diff", max(abs(T.score([float(v) for v in x]) - p) for x, p in zip(X, b.predict(X), strict=False)), os.path.getsize(OUT))
    print("time", round(time.time() - t0), "s")
