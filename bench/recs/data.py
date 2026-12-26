"""Prepare the time split: el.parquet → d.pkl (run from the data folder, see README.md).

`python data.py second.csv.gz d2.pkl 2019-10-25` prepares another shop: only a test part, statistics come from before that day."""

import sys

sys.path.insert(0, "lib")
import pickle
import random
from collections import defaultdict

import numpy as np
import pandas as pd

SECOND = sys.argv[1:]
d = (pd.read_csv(SECOND[0]) if SECOND else pd.read_parquet("el.parquet")).dropna(subset=["user_session"])
d = d[d.event_type.isin(["view", "cart", "purchase"])]
d["ts"] = pd.to_datetime(d.event_time.str[:19]).astype("datetime64[s]").astype("int64")
d["w"] = d.event_type.map({"view": 0, "cart": 1, "purchase": 2}).astype(int)
d["price"] = d.price.astype(float)
d = d.drop_duplicates(["ts", "w", "product_id", "user_id"]).sort_values(["user_id", "ts", "w"], kind="stable")
d["cat"] = d.category_code.fillna("id:" + d.category_id.astype(str).str[-6:])
items = {p: i for i, p in enumerate(d.product_id.unique())}
d["i"] = d.product_id.map(items)
T1 = int(pd.Timestamp("2021-01-01").timestamp())
T2 = int(pd.Timestamp(SECOND[2] if SECOND else "2021-02-01").timestamp())
last = d.groupby("i").last()
cat = last.cat.reindex(range(len(items))).tolist()
brand = [b if isinstance(b, str) else None for b in last.brand.reindex(range(len(items)))]
hist = defaultdict(list)
for u, i, t, w, p in zip(d.user_id, d.i, d.ts, d.w, d.price, strict=False):
    hist[u].append((t, i, w, p))
rnd = random.Random(7)


def queries(lo, hi, buy_only):
    out = []
    for u, h in hist.items():
        in_w = [k for k, e in enumerate(h) if lo <= e[0] < hi]
        if len(in_w) < 2:
            continue
        buys = [k for k in in_w if h[k][2] == 2]
        if buys:
            # everything before the first purchase of this shopping episode; the cut is random
            f = buys[0]
            first = in_w[0]
            if f == first:
                later = [k for k in buys if h[k][0] - h[f][0] > 1800]
                if not later:
                    continue
                f = later[0]
            cut = rnd.randint(max(first + 1, 1), f)
            fut = [e for e in h[cut:] if e[0] < hi and e[0] <= h[f][0] + 1800]
            tgt = {}
            for e in fut:
                tgt[e[1]] = max(tgt.get(e[1], 0), e[2] + 1)
        elif buy_only:
            continue
        else:
            cut = rnd.randint(in_w[0] + 1, in_w[-1])
            tgt = {}
            for e in h[cut:]:
                if e[0] < hi:
                    tgt[e[1]] = max(tgt.get(e[1], 0), e[2] + 1)
        out.append((u, h[:cut][-50:], tgt))
    return out


te = queries(T2, 1 << 40, True)
tr = [] if SECOND else [q + (c,) for c in range(4) for q in queries(T1, T2, False)]
pickle.dump(dict(n=len(items), cat=cat, brand=brand, hist=dict(hist), T1=T1, T2=T2, tr=tr, te=te), open(SECOND[1] if SECOND else "d.pkl", "wb"))


def seg(q):
    b = [i for i, g in q[2].items() if g == 3]
    seen = {e[1] for e in q[1]}
    return "seen" if set(b) <= seen else "new"


from collections import Counter

print("train q", len(tr), "with buy", sum(3 in q[2].values() for q in tr))
print("test buy q", len(te), Counter(seg(q) for q in te))
print("hist len", np.percentile([len(q[1]) for q in te], [10, 50, 90]))
