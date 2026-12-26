"""The real check: 20 000 real products and the visits of another shop go into a Prilavok database, then real buyers are
replayed through app.recs.engine.recommend, the function that answers on the site. Run from the data folder:

  site_check.py dev|test [buyers] [cold]     dev = January, for fixing; test = February or, with RECS_DATA, another shop
"""

import json
import math
import os
import random
import sqlite3
import sys
import tempfile
import time
from collections import defaultdict
from multiprocessing import Pool
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[2]), str(Path(__file__).parent)]
import numpy as np

NAMES = {0: "offer_viewed", 1: "cart_added"}
LETTERS = "абвгдежзик"


def name(i):
    """the dataset has no names: letters only, so that the rules about names neither help nor harm"""
    return "изделие " + "".join(LETTERS[int(c)] for c in str(i))


def fill(path, D, T, top, price, cold):
    os.environ.update(PRILAVOK_ENV_FILE="", PRILAVOK_DB_PATH=str(path))
    from app import db

    db.init_db()
    c = sqlite3.connect(path)
    c.execute("INSERT INTO shops(shop_id,name,feed_url,payment_mode,status,created_at,pickup_json) VALUES ('s','S','https://x/','simulator','active',0,'{}')")
    c.executemany(
        "INSERT INTO offers(shop_id,offer_id,name,price,currency,available,vendor,category,params_json,updated_at) VALUES ('s',?,?,?,'RUB',1,?,?,'{}',0)",
        [(str(i), name(i), f"{max(price[i], 0.01):.2f}", D["brand"][i], D["cat"][i]) for i in top],
    )
    n, sold = 0, set(top)

    def add(buyer, h):
        ev, orders = [], []
        for t, i, w, p in h:
            if i not in sold:
                continue
            if w < 2:
                ev.append((t, NAMES[w], buyer, "s", json.dumps({"offer_id": str(i), "price": p})))
            else:
                ev.append((t, "payment_succeeded", buyer, "s", "{}"))
                orders.append((f"{buyer}-{t}-{i}", "s", buyer, "paid", json.dumps([{"offer_id": str(i), "name": name(i), "price": p, "qty": 1}]), str(p), "RUB", "", t, t))
        c.executemany("INSERT INTO events(ts,name,buyer_id,shop_id,props_json) VALUES (?,?,?,?,?)", ev)
        c.executemany("INSERT OR IGNORE INTO orders(order_id,shop_id,buyer_id,status,items_json,total,currency,cart_hash,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)", orders)
        return len(ev)

    if not cold:
        for u, h in D["hist"].items():
            n += add(f"w{u}", [e for e in h if e[0] < T])
    c.commit()
    return c, add, n


def ask(a):
    path, cold, chunk = a
    os.environ.update(PRILAVOK_ENV_FILE="", PRILAVOK_DB_PATH=str(path))
    from app.recs import engine

    out = []
    clock = {"t": chunk[0][5]}
    engine.time = type("T", (), {"time": staticmethod(lambda: clock["t"]), "perf_counter": staticmethod(time.perf_counter)})
    engine.warm(engine.load(None), clock["t"])  # statistics of the days before the test, then frozen
    engine._warm["at"] = float("inf")
    for buyer, now, cart, buy, seen, _ in chunk:
        clock["t"] = now
        t = time.perf_counter()
        r = engine.recommend(buyer, cart=[("s", str(i)) for i in cart])
        ms = (time.perf_counter() - t) * 1000
        out.append((buyer, [int(o["offer_id"]) for o in r["again"]], [int(o["offer_id"]) for o in r["for_you"]], cart, buy, seen, ms, r["learned"]))
    return out


if __name__ == "__main__":
    from models import D, Stats
    from train import ci

    mode, n = sys.argv[1], int((sys.argv + ["1200"])[2])
    cold = "cold" in sys.argv
    T = D["T1"] if mode == "dev" else D["T2"]
    S = Stats(T)
    top = S.top[:20000]
    sold, price, CAT = set(top), S.price, D["cat"]
    te = [q for q in (D["tr"] if mode == "dev" else D["te"]) if 3 in q[2].values() and (mode != "dev" or q[3] == 0)]
    te = random.Random(11).sample(te, min(n, len(te)))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        path = Path(d) / "shop.db"
        c, add, events = fill(path, D, T, top, price, cold)
        jobs = []
        for k, q in enumerate(te):
            add(f"bench:{k}", q[1])
            last = {}
            for e in q[1]:
                last[e[1]] = max(last.get(e[1], 0), e[2]) if e[2] < 2 else 0  # bought → the cart is empty again
            buy = [i for i, g in q[2].items() if g == 3 and i in sold]
            jobs.append((f"bench:{k}", q[1][-1][0] + 60, [i for i, w in last.items() if w == 1 and i in sold], buy, {e[1] for e in q[1]}, T))
        c.commit()
        c.close()
        print("products", len(top), "types", len({CAT[i] for i in top}), "events of earlier visitors", events, "buyers", len(jobs), flush=True)
        with Pool(4) as pool:
            R = [x for z in pool.map(ask, [(path, cold, jobs[k::4]) for k in range(4)]) for x in z]
    M = defaultdict(list)
    for u, again, new, cart, buy, seen, ms, learned in R:
        page = again + new
        M["ms"].append(ms)
        M["cards"].append(len(page))
        M["learned"].append(learned)
        for i in buy:

            def near(js, i=i):
                return any(CAT[j] == CAT[i] and abs(math.log(max(price[j], 0.01) / max(price[i], 0.01))) <= math.log(1.25) for j in js)

            for g, ok in (("all purchases", True), ("not in the cart yet", i not in cart), ("never seen before", i not in seen)):
                if ok:
                    got = page + cart if g == "all purchases" else page  # what lies in the cart is found already
                    M[g + ": exact product"].append((i in got, u))
                    M[g + ": needed type"].append((any(CAT[j] == CAT[i] for j in got), u))
                    M[g + ": needed type, price +-25%"].append((near(got), u))
    print("answer ms: median", round(np.median(M["ms"])), "95%", round(np.percentile(M["ms"], 95)), "| cards", round(np.mean(M["cards"]), 1), "| own statistics", np.mean(M["learned"]))
    for k, v in sorted(M.items()):
        if ":" in k:
            print(f"  {k:48s}", ci([float(a) for a, _ in v], [b for _, b in v]))
