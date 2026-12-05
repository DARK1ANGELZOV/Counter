"""Does the AI agent find the right product where plain catalog search does not? Measured, not claimed.

20 requests worded the way people describe a NEED, not a product name («чем сделать дырку в бетонной
стене», «полить огород»), plus a few typos and product names as a control group,
and a held-out group of 12 need requests that was never used to tune the agent. Each request runs twice
over the same live catalog:
  * direct — the «без ИИ» mode: the words of the request go to find_offers (FTS with stemming);
  * agent  — the buyer agent (the configured LLM) decides what to search for and calls the same tools.
A request counts as solved when an offer that fits the need is among the top 3 by relevance of the last
search shown to the buyer, and respects the budget if one was given.

Usage: python -m bench.ai_value [--save]     (buyers are bench:*, excluded from product metrics)
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app import db
from app.agents import buyer_agent
from app.mcp import tools

# (id, request, need: regex over the offer name, budget, group)
CASES: list[tuple[str, str, str, float | None, str]] = [
    ("wall", "чем сделать дырку в бетонной стене", r"перфоратор", None, "need"),
    ("grass", "надо подстричь траву на участке", r"триммер|газонокосилк", None, "need"),
    ("water", "чем полить огород", r"шланг", None, "need"),
    ("run", "что обуть для пробежек по утрам", r"кроссовки (беговые|трейловые)", None, "need"),
    ("power", "чтобы телефон не разрядился в походе", r"внешний аккумулятор", None, "need"),
    ("clean", "убирать квартиру без проводов", r"пылесос", None, "need"),
    ("picnic", "музыка на пикнике у реки", r"колонка", None, "need"),
    ("wifi", "дома плохо ловит интернет, что купить", r"роутер", None, "need"),
    ("pipe", "распилить металлическую трубу", r"болгарка|ушм", None, "need"),
    ("screws", "закрутить саморезы, собрать шкаф", r"шуруповёрт|шуруповерт", None, "need"),
    ("kettle", "вскипятить воду на кухне", r"чайник", None, "need"),
    ("yoga", "заниматься йогой дома", r"коврик", None, "need"),
    ("base", "залить фундамент для бани", r"смесь цементная", None, "need"),
    ("beds", "вскопать грядки", r"лопата", None, "need"),
    ("commute", "ездить на работу по городу", r"велосипед городской", None, "need"),
    ("gloves", "защитить руки при работе в саду", r"перчатки", None, "need"),
    ("sport_ears", "уши для бега до 4000", r"наушники", 4000, "need"),
    ("typo", "перфаратор подешевле", r"перфоратор", None, "control"),
    ("cheap_tws", "беспроводные наушники до 3000", r"наушники", 3000, "control"),
    ("drill_bit", "бур по бетону для перфоратора", r"бур ", None, "control"),
    # Held out: written before the need → product-type step was built and never used to tune it.
    ("h_podcast", "слушать подкасты в метро", r"наушники", None, "holdout"),
    ("h_shelf", "повесить полку на кирпичную стену", r"перфоратор|дрель", None, "holdout"),
    ("h_trails", "кататься по лесным тропам", r"велосипед горный|кроссовки трейловые", None, "holdout"),
    ("h_arms", "накачать руки дома", r"гантели", None, "holdout"),
    ("h_tea", "заварить чай в офисе", r"чайник", None, "holdout"),
    ("h_dust", "пыль под диваном, а убирать некогда", r"пылесос", None, "holdout"),
    ("h_lawn", "газон совсем зарос", r"газонокосилк|триммер", None, "holdout"),
    ("h_trip", "зарядить телефон в поездке", r"внешний аккумулятор", None, "holdout"),
    ("h_dowel", "просверлить отверстие под дюбель в бетоне", r"перфоратор|бур |дрель", None, "holdout"),
    ("h_dacha", "громкий звук на даче без розетки", r"колонка", None, "holdout"),
    ("h_room", "wi-fi не добивает до дальней комнаты", r"роутер", None, "holdout"),
    ("h_bolt", "срезать ржавый болт", r"болгарка|ушм", None, "holdout"),
]
_BUDGET = re.compile(r"\s*(?:до|дешевле|не дороже)\s*(\d[\d\s]*)\s*(?:₽|руб\w*)?", re.I)


def top3(result: dict[str, Any]) -> list[dict[str, Any]]:
    offers = [o for g in result.get("shops", []) for o in g.get("offers", [])]
    return sorted(offers, key=lambda o: o.get("relevance_rank", 99))[:3]


def solved(offers: list[dict[str, Any]], need: str, budget: float | None) -> bool:
    return any(re.search(need, o["name"].lower()) and (budget is None or float(o["price"]) <= budget) for o in offers)


def run_direct(text: str, buyer: str) -> dict[str, Any]:
    m = _BUDGET.search(text)
    args: dict[str, Any] = {"query": _BUDGET.sub(" ", text).strip(), "limit_per_shop": 6}
    if m:
        args["max_price"] = float(m.group(1).replace(" ", ""))
    t0 = time.perf_counter()
    r = tools.run("find_offers", args, buyer, "bench")
    return {"s": round(time.perf_counter() - t0, 2), "top3": top3(r["result"]) if r["ok"] else [], "query": args["query"]}


def run_agent(text: str, buyer: str) -> dict[str, Any]:
    sid = buyer_agent.new_session(buyer)["session_id"]
    t0 = time.perf_counter()
    evs = buyer_agent.chat(sid, text)
    s = round(time.perf_counter() - t0, 1)
    searches = [e for e in evs if e["type"] == "tool" and e["name"] == "find_offers" and e["ok"]]
    reply = next((e["text"] for e in reversed(evs) if e["type"] == "assistant"), "")
    last = searches[-1] if searches else None
    return {"s": s, "top3": top3(last["result"]) if last else [], "query": (last or {}).get("args", {}).get("query"),
            "understood_as": ((last or {}).get("result") or {}).get("understood_as", {}).get("product_types"),
            "searches": len(searches), "reply": reply[:300]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--save", action="store_true")
    a = ap.parse_args()
    db.init_db()
    if not buyer_agent.llm_available():
        raise SystemExit("LLM недоступна: сравнивать не с чем")
    rows = []
    for cid, text, need, budget, group in CASES:
        buyer = f"bench:ai_value:{uuid.uuid4().hex[:8]}"
        d, g = run_direct(text, buyer), run_agent(text, buyer)
        row = {"id": cid, "group": group, "request": text,
               "direct": {**d, "solved": solved(d["top3"], need, budget), "top3": [o["name"] for o in d["top3"]]},
               "agent": {**g, "solved": solved(g["top3"], need, budget), "top3": [o["name"] for o in g["top3"]]}}
        rows.append(row)
        print(f"{cid:11} direct={'+' if row['direct']['solved'] else '-'} agent={'+' if row['agent']['solved'] else '-'} "
              f"{g['s']:5}s  agent searched: {g['query']!r} → {g['understood_as']}", flush=True)

    def rate(group: str | None, mode: str) -> dict[str, Any]:
        rs = [r for r in rows if group is None or r["group"] == group]
        n = sum(r[mode]["solved"] for r in rs)
        return {"solved": n, "total": len(rs), "pct": round(100 * n / len(rs))}
    with db.connect() as conn:
        n_offers = conn.execute("SELECT COUNT(*) FROM offers o JOIN shops s USING(shop_id) "
                                "WHERE s.status='active'").fetchone()[0]
    out = {
        "date_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "model": buyer_agent.model_name(), "provider": buyer_agent.provider(),
        "catalog_offers": n_offers,
        "need_requests": {"direct": rate("need", "direct"), "agent": rate("need", "agent")},
        "control_requests": {"direct": rate("control", "direct"), "agent": rate("control", "agent")},
        "holdout_requests": {"direct": rate("holdout", "direct"), "agent": rate("holdout", "agent")},
        "all": {"direct": rate(None, "direct"), "agent": rate(None, "agent")},
        "agent_median_s": statistics.median(r["agent"]["s"] for r in rows),
        "direct_median_s": statistics.median(r["direct"]["s"] for r in rows),
        "solved_only_by_agent": [r["id"] for r in rows if r["agent"]["solved"] and not r["direct"]["solved"]],
        "solved_only_by_direct": [r["id"] for r in rows if r["direct"]["solved"] and not r["agent"]["solved"]],
        "method": "top-3 by relevance of the last search shown to the buyer contains an offer that fits the need "
                  "(and the budget). Same live catalog, same tools; only who formulates the search differs.",
        "rows": rows,
    }
    print(json.dumps({k: v for k, v in out.items() if k != "rows"}, ensure_ascii=False, indent=1))
    if a.save:
        Path("docs/results/ai_value.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
