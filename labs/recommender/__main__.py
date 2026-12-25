"""python -m labs.recommender demo [--out DIR] [--db FILE] [--ollama URL --model NAME --num-ctx N]
   python -m labs.recommender one PROFILE.json [--db FILE]

demo: every test profile → result.json + report.html, plus a price/stock change on the throwaway catalog.
one:  one profile (the format of profiles.json → "profile") → JSON on stdout.
Without --db a temporary catalog is built from demo_feeds/. A database given with --db is opened read-only.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import tempfile
from datetime import date
from pathlib import Path
from typing import Any

from labs.recommender import demo_db, report
from labs.recommender.catalog import Catalog
from labs.recommender.engine import Profile, recommend
from labs.recommender.interpret import ollama
from labs.recommender.taxonomy import KINDS

HERE = Path(__file__).parent


def verdict(case: dict[str, Any], res: dict[str, Any], with_llm: bool) -> list[str]:
    """What the profile expected and did not get (empty = as expected)."""
    got = {k for k, v in KINDS.items() if any(i["kind"] == v.title for i in res["items"])}
    miss = [k for k in case["expect"] + (case.get("expect_llm", []) if with_llm else []) if not got & set(k.split("|"))]
    bad = sorted(got) if "*" in case["forbid"] else sorted(got & set(case["forbid"]))
    return [f"нет ожидаемого: {k}" for k in miss] + [f"лишнее: {k}" for k in bad]


def live_change(path: Path, case: dict[str, Any], today: date) -> dict[str, Any]:
    """The picked offer gets dearer, then its replacement sells out: every next request must react. Throwaway database only."""
    prof, cat = Profile(**case["profile"]), Catalog(path)
    steps = [("Исходные данные", recommend(prof, cat, today=today))]
    top = next(i for i in steps[0][1]["items"] if i["other_shops"])      # a product sold by several shops shows the switch
    cur = top
    for title, sql in (("Этот магазин поднял цену на 40 %", "UPDATE offers SET price=printf('%.2f', price*1.4) WHERE shop_id=? AND offer_id=?"),
                       ("У нового магазина товар закончился", "UPDATE offers SET available=0 WHERE shop_id=? AND offer_id=?")):
        conn = sqlite3.connect(path)
        with conn:
            conn.execute(sql, (cur["shop_id"], cur["offer_id"]))
        conn.close()
        steps.append((title, recommend(prof, cat, today=today)))
        cur = next((i for i in steps[-1][1]["items"] if i["kind"] == top["kind"]), cur)
    return {"product": top["name"], "steps": [
        {"title": t, "pick": next(({k: i[k] for k in ("name", "shop_name", "price", "total")} for i in r["items"] if i["kind"] == top["kind"]), None)}
        for t, r in steps]}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=("demo", "one"))
    ap.add_argument("profile", nargs="?")
    ap.add_argument("--db")
    ap.add_argument("--out", default="labs/recommender/out")
    ap.add_argument("--limit", type=int, default=5)
    ap.add_argument("--ollama")
    ap.add_argument("--model", default="qwen3.5:4b")
    ap.add_argument("--num-ctx", type=int, default=8192)
    a = ap.parse_args()
    ask = ollama(a.ollama, a.model, a.num_ctx) if a.ollama else None
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        path = Path(a.db) if a.db else demo_db.build(Path(tmp) / "demo.db")
        cat = Catalog(path)
        if a.mode == "one":
            if not a.profile:
                ap.error("нужен файл профиля")
            res = recommend(Profile(**json.loads(Path(a.profile).read_text(encoding="utf-8"))), cat, limit=a.limit, ask=ask)
            sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
            print(json.dumps(res, ensure_ascii=False, indent=1))
            return 0
        data = json.loads((HERE / "profiles.json").read_text(encoding="utf-8"))
        today = date.fromisoformat(data["today"])
        cases = []
        for c in data["profiles"]:
            res = recommend(Profile(**c["profile"]), cat, limit=a.limit, today=today, ask=ask)
            cases.append({"profile": c["profile"], "result": res, "problems": verdict(c, res, bool(ask))})
        out = {"source": "снимок каталога сайта" if a.db else "демо-фиды Прилавка", "today": data["today"], "llm": a.model if ask else None, "cases": cases,
               "live": None if a.db else live_change(path, next(c for c in data["profiles"] if c["profile"]["user_id"] == "test-traveller"), today)}
        dest = Path(a.out)
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "result.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        (dest / "report.html").write_text(report.html(out), encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    for c in cases:
        print(f"{'OK ' if not c['problems'] else 'НЕТ'} {c['profile']['title']} · {c['result']['ms']} мс {c['problems'] or ''}")
        for i in c["result"]["items"]:
            print(f"      {i['score']:.2f}  {i['name']} — {i['price']} ₽, {i['shop_name']}\n            {'; '.join(i['reasons'])}"
                  + (f"\n            ! {'; '.join(i['warnings'])}" if i["warnings"] else ""))
        for n in c["result"]["notes"]:
            print("      ·", n)
    if out["live"]:
        for s in out["live"]["steps"]:
            print(s["title"], "→", s["pick"])
    return int(any(c["problems"] for c in cases))


if __name__ == "__main__":
    raise SystemExit(main())
