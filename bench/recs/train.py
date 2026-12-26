"""Train and check the ranker on real purchases (see bench/recs/README.md). Needs numpy, pandas, lightgbm; run from the data folder.

  train.py cv                  January only, 3 folds by buyer: choose settings here
  train.py final ranker.json   train on January, check on February, write the model and links.json
  train.py check ranker.json   RECS_DATA=another shop: nothing is trained or tuned, the ready model is only measured
"""

import bisect
import json
import math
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
LINKS = sys.argv[1:2] == ["check"]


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
        s.t20 = set(s.top[:CATALOG])
        s.b20 = {c: [i for i in ids if i in s.t20] for c, ids in s.bycat.items()}
        s.bp = {c: sorted((s.price[i], i) for i in ids) for c, ids in s.b20.items()}
        s.mixed = {c: random.Random(len(ids)).sample(ids, len(ids)) for c, ids in s.b20.items()}  # no hidden order by popularity
        s.links, s.first_prior = s.ct, s.prior
        if LINKS:  # another shop without statistics knows only what was learned in the first one
            s.links, s.first_prior = json.loads(Path("links.json").read_text(encoding="utf-8"))
        _c[T] = s
    return _c[T]


CATALOG = 20000                      # the shop sells the 20 000 most popular products of the period before the test


def warm(S, q, _=0):
    """the big catalog with visit statistics: co-visitation + popular and nearest in price inside the recent types"""
    r = recent(q)
    out = dict.fromkeys(i for i, _ in sorted(covis(S, q).items(), key=lambda x: -x[1])[:200])
    for k in dict.fromkeys(CAT[i] for i in r[:4]):
        out.update(dict.fromkeys(S.b20.get(k, [])[:80]))
    for a in r[:4]:
        if (p := S.price.get(a)) is not None:
            L = S.bp.get(CAT[a], [])
            k = bisect.bisect(L, (p, -1))
            out.update(dict.fromkeys(i for _, i in L[max(0, k - 25) : k + 25]))
    for k, _ in sorted(((b, v) for i in r[:3] for b, v in S.ct.get(CAT[i], {}).items()), key=lambda x: -x[1])[:5]:
        out.update(dict.fromkeys(S.b20.get(k, [])[:3]))
    return [i for i in out if i in S.t20]


def cold(S, q, _=0):
    """the same catalog on its first day, no statistics at all: recent and linked types, nearest prices, the same brands"""
    r, last = recent(q), {}
    for i, p in dict.fromkeys((e[1], e[3]) for e in q[1]):
        last[CAT[i]] = p
    had = list(dict.fromkeys(CAT[i] for i in r))[:6]
    brands = {BR[i] for i in r[:10] if BR[i]}
    w = defaultdict(float)
    for a in had:
        for b, v in S.links.get(a, {}).items():
            w[b] = max(w[b], v)
    out = {}
    for k in had + [b for b in sorted(w, key=lambda b: -w[b]) if b not in had][:6]:
        p, L = last.get(k), S.mixed.get(k, [])
        L = sorted(L, key=lambda i: (abs(math.log(max(S.price[i], 0.01) / max(p, 0.01))) if p else 0) - 0.15 * (BR[i] in brands))
        out.update(dict.fromkeys(L[: 80 if k in had else 12]))
    return list(out)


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


SHOPS = {"warm": warm, "cold": cold, "small": small, "site": site}
TRAIN_ON = ("warm", "cold", "warm", "site", "cold", "small")
AGAIN, NEW, OWN, OTHER = 6, 12, 8, 1  # places on the page, chosen on January; the same numbers are in app/recs/engine.py


def shelf(q, order, cand, trans, n=NEW, own=OWN, other=OTHER, related=0.15):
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
    trans, prior = (S.links, S.first_prior) if cold else (S.ct, S.prior)
    now = q[1][-1][0] + 60
    ev = [Event(t, i, w, p, CAT[i], BR[i]) for t, i, w, p in q[1]]
    p = Profile(ev, now, trans, S.pct)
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
            prior.get(CAT[i], 0.6 if LINKS else 0.0),
        )
        for i in cand
    ]


def job(a):
    T, q, n, train = a
    S = stats(T)
    out = []
    for mode in SHOPS if not train else (TRAIN_ON[n % 6],):
        cand = SHOPS[mode](S, q, n)
        seen = {e[1] for e in q[1]}
        cand = [i for i in cand if i not in seen]  # already seen products live on their own shelf
        X = feats(S, q, cand, mode != "warm", mode in ("small", "site"))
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
        out.append((mode, cand, np.array(X, np.float32).reshape(-1, len(NAMES)), y))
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


def ready_scores(t, X):
    """Trees.score of app/recs/features.py for many rows at once"""
    X = np.asarray(X, float)
    out = np.zeros(len(X))
    for tree in t.trees:
        feat, thr, left, right, nan_left, leaf = (np.array(a) for a in tree)
        n = np.zeros(len(X), int)
        while (live := np.flatnonzero(n >= 0)).size:
            k = n[live]
            x = X[live, feat[k]]
            n[live] = np.where(np.where(np.isnan(x), nan_left[k] == 1, x <= thr[k]), left[k], right[k])
        out += leaf[~n]
    return out


def ci(rows, who):
    """mean and 95 % interval; buyers, not purchases, are resampled"""
    by = defaultdict(list)
    for v, u in zip(rows, who, strict=True):
        by[u].append(v)
    a = np.array([(sum(v), len(v)) for v in by.values()], float)
    g = np.random.default_rng(0)
    bs = [(lambda z: z[0] / z[1])(a[g.integers(0, len(a), len(a))].sum(0)) for _ in range(1000)]
    return f"{np.mean(rows):.3f} ({np.percentile(bs, 2.5):.3f}-{np.percentile(bs, 97.5):.3f}, n={len(rows)})"


if __name__ == "__main__":
    MODE, OUT = sys.argv[1], (sys.argv + [""])[2]
    t0 = time.time()
    T1, T2 = D["T1"], D["T2"]
    TT = T1 if MODE == "cv" else T2
    A, M = [], {}
    if MODE != "check":
        new = [q for q in D["tr"] if set(q[2]) - {e[1] for e in q[1]}]
        buy = [q for q in new if 3 in q[2].values()]
        rest = [q for q in new if 3 not in q[2].values()]
        random.Random(1).shuffle(rest)
        tr = buy * 2 + rest[:20000]
        random.Random(1).shuffle(tr)
    te = [q for q in D["tr"] if q[3] < 2 and 3 in q[2].values()] if MODE == "cv" else D["te"]
    if len(te) > 12000:
        te = random.Random(5).sample(te, 12000)
    modes = ("warm", "cold") if MODE == "check" else tuple(SHOPS)
    with Pool(5) as pool:
        if MODE != "check":
            A = pool.map(job, [(T1, q, n, True) for n, q in enumerate(tr)], 200)
            A = [(int(q[0]) % 3, x[0]) for q, x in zip(tr, A, strict=True) if x]
        B = pool.map(job, [(TT, q, 10**6 + n, False) for n, q in enumerate(te)], 50)
    print("features", round(time.time() - t0), "s, train", len(A), "test buyers", len({q[0] for q in te}), flush=True)

    def fit(rows):
        import lightgbm as lgb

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
            min_data_in_leaf=150,
            feature_fraction=0.7,
            bagging_fraction=0.8,
            bagging_freq=1,
            lambda_l2=5,
            lambdarank_truncation_level=15,
            verbosity=-1,
            num_threads=8,
            seed=7,
        )
        return lgb.train(prm, ds, 300)

    S = stats(TT)
    if MODE == "check":
        ready = Trees(json.loads(Path(OUT).read_text(encoding="utf-8")))

        def predict(q, X):
            return ready_scores(ready, X)
    else:
        M = {k: fit([r for g, r in A if g != k]) for k in range(3)} if MODE == "cv" else dict.fromkeys(range(3), fit([r for _, r in A]))

        def predict(q, X):
            return M[int(q[0]) % 3].predict(X) if len(X) else np.zeros(0)

        if MODE == "final":
            export(M[0], OUT, {})
            Path("links.json").write_text(json.dumps([S.ct, S.prior]), encoding="utf-8")
            X = B[0][0][2]
            T = Trees(json.loads(Path(OUT).read_text()))
            one = [T.score([float(v) for v in x]) for x in X]
            print("export max diff", np.abs(one - M[0].predict(X)).max(), np.abs(one - ready_scores(T, X)).max())
    print("model ready", round(time.time() - t0), "s", flush=True)
    tm = NAMES.index("trans_max")
    all_b = [i for q in te for i, g in q[2].items() if g == 3]
    print("purchases of products from the catalog of", len(S.t20), ":", round(np.mean([i in S.t20 for i in all_b]), 3))
    for m, mode in enumerate(SHOPS):
        if mode not in modes:
            continue
        R = defaultdict(list)
        for q, x in zip(te, B, strict=True):
            cand, X = x[m][1], x[m][2]
            sold = set(cand) if mode in ("small", "site") else S.t20
            seen = recent(q)
            s = predict(q, X)
            rec = shelf(q, np.argsort(-s, kind="stable"), cand, X[:, tm])
            # what is in the cart or on the first shelf is not offered twice
            page = [i for i in seen if i in sold or mode in ("small", "site")][:AGAIN] + rec
            cart = {e[1] for e in q[1] if e[2] == 1}
            pop = S.top[: AGAIN + NEW]
            for i, g in q[2].items():
                if g != 3 or (i not in sold and i not in seen) or (mode in ("warm", "cold") and i not in S.t20):
                    continue
                types = {CAT[j] for j in page}
                close = any(CAT[j] == CAT[i] and abs(math.log(max(S.price.get(j, 1), 0.01) / max(S.price.get(i, 1), 0.01))) <= math.log(1.25) for j in page)
                for k, v in (("exact product, all purchases", i in page), ("needed type, all purchases", CAT[i] in types), ("needed type and price +-25%", close)):
                    R[k].append((v, q[0]))
                if i not in cart:
                    R["exact product, not in the cart yet"].append((i in page, q[0]))
                if i not in seen:
                    R["exact product, never seen before"].append((i in rec, q[0]))
                    R["needed type, never seen before"].append((CAT[i] in {CAT[j] for j in rec}, q[0]))
                R["(popular products: exact)"].append((i in pop, q[0]))
                R["(popular products: type)"].append((CAT[i] in {CAT[j] for j in pop}, q[0]))
        print("==", mode, "candidates", round(np.mean([len(x[m][1]) for x in B]), 1))
        for k, v in R.items():
            print(f"  {k:36s}", ci([float(a) for a, _ in v], [u for _, u in v]), flush=True)
    print("time", round(time.time() - t0), "s")
