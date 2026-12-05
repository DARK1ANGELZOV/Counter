"""Metrics for /lab computed ONLY from recorded events, orders and experiment records."""
from __future__ import annotations

import json
import statistics
from collections import Counter, defaultdict
from decimal import Decimal
from typing import Any

from app.db import connect

EXPERIMENT_TASKS = [
    {"id": "drill", "title": "Купите перфоратор для бетона до 10 000 ₽ с самовывозом",
     "criteria": "SDS-plus, для бетона, цена ≤ 10 000 ₽, в наличии, самовывоз"},
    {"id": "bits", "title": "Купите набор или бур SDS-plus по бетону подешевле с доставкой",
     "criteria": "бур/набор SDS-plus, минимальная итоговая цена с доставкой"},
    {"id": "grinder", "title": "Купите болгарку (УШМ) 125 мм до 6 000 ₽",
     "criteria": "УШМ, диск 125 мм, ≤ 6 000 ₽"},
    {"id": "cheapest", "title": "Найдите, где дешевле всего купить перфоратор Вихрь П-800",
     "criteria": "тот же товар, минимальная итоговая стоимость"},
]
_EXCLUDE = ("bench:", "verify:", "rt:")


def _q(values: list[float], p: float) -> float | None:
    if not values:
        return None
    v = sorted(values)
    k = (len(v) - 1) * p
    lo = int(k)
    hi = min(lo + 1, len(v) - 1)
    return round(v[lo] + (v[hi] - v[lo]) * (k - lo), 2)


def _events() -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM events ORDER BY id").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        if (d.get("buyer_id") or "").startswith(_EXCLUDE):
            continue
        d["props"] = json.loads(d.pop("props_json") or "{}")
        out.append(d)
    return out


def compute() -> dict[str, Any]:
    ev = _events()
    by_name: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in ev:
        by_name[e["name"]].append(e)

    def sessions(name: str) -> set[str]:
        return {e["session_id"] for e in by_name[name] if e["session_id"]}

    stages = [("Сессии", sessions("session_started") | sessions("search_performed") | sessions("query_submitted")),
              ("Поиск", sessions("search_performed")), ("Заказ оформлен", sessions("checkout_created")),
              ("Ссылка на оплату", sessions("payment_link_issued")), ("Оплачено", sessions("payment_succeeded"))]
    base = len(stages[0][1]) or 0
    funnel = [{"stage": n, "sessions": len(s), "pct_of_start": round(100 * len(s) / base, 1) if base else None}
              for n, s in stages]
    searched = len(stages[1][1])
    t_link = [e["props"]["s_since_session_start"] for e in by_name["payment_link_issued"]
              if e["props"].get("s_since_session_start") is not None]
    t_paid = [e["props"]["s_since_session_start"] for e in by_name["payment_succeeded"]
              if e["props"].get("s_since_session_start") is not None]
    searches = by_name["search_performed"]
    csat = [e["props"] for e in by_name["csat_submitted"]]
    rel = [e["props"].get("rating") for e in by_name["relevance_rated"] if e["props"].get("rating")]
    savings = [float(e["props"]["saving"]) for e in by_name["offers_compared"] if e["props"].get("saving")]

    with connect() as conn:
        orders = [dict(r) for r in conn.execute(
            "SELECT o.*, s.name AS shop_name, s.payment_mode FROM orders o JOIN shops s USING(shop_id)").fetchall()]
        attempts = [dict(r) for r in conn.execute("SELECT order_id, status FROM payment_attempts").fetchall()]
        shops = [dict(r) for r in conn.execute("SELECT * FROM shops").fetchall()]
    orders = [o for o in orders if not o["buyer_id"].startswith(_EXCLUDE)]
    att_by: dict[str, list[str]] = defaultdict(list)
    for a in attempts:
        att_by[a["order_id"]].append(a["status"])
    per_shop: dict[str, dict[str, Any]] = {}
    per_channel: dict[str, dict[str, Any]] = defaultdict(lambda: {"orders": 0, "paid": 0})
    for o in orders:
        sh = per_shop.setdefault(o["shop_id"], {"shop": o["shop_name"], "gateway": o["payment_mode"], "orders": 0,
                                                "paid": 0, "paid_amount": Decimal("0"), "failed_attempts": 0,
                                                "recovered": 0})
        sh["orders"] += 1
        sh["failed_attempts"] += att_by[o["order_id"]].count("canceled")
        ch = per_channel[o.get("channel") or "unknown"]
        ch["orders"] += 1
        if o["status"] == "paid":
            sh["paid"] += 1
            sh["paid_amount"] += Decimal(o["total"])
            ch["paid"] += 1
            if "canceled" in att_by[o["order_id"]]:
                sh["recovered"] += 1
    for sh in per_shop.values():
        sh["conversion_order_to_paid_pct"] = round(100 * sh["paid"] / sh["orders"], 1) if sh["orders"] else None
        sh["paid_amount"] = f"{sh['paid_amount']}"
    onboarding = [e["props"].get("total_ms") for e in by_name["shop_connect_finished"] if e["props"].get("total_ms")]
    with connect() as conn:
        verify = [json.loads(r[0]) for r in conn.execute(
            "SELECT summary_json FROM bench_runs WHERE kind='shop_verify' ORDER BY id DESC LIMIT 50").fetchall()]
    real_paid = sum(Decimal(o["total"]) for o in orders if o["status"] == "paid" and o["payment_mode"] == "yookassa_mcp")
    sim_paid = sum(Decimal(o["total"]) for o in orders if o["status"] == "paid" and o["payment_mode"] == "simulator")
    return {
        "funnel": funnel,
        "conversion_query_to_paid_pct": round(100 * len(stages[4][1]) / searched, 1) if searched else None,
        "time_to_payment_link_s": {"median": _q(t_link, .5), "p75": _q(t_link, .75), "n": len(t_link)},
        "time_to_paid_s": {"median": _q(t_paid, .5), "p75": _q(t_paid, .75), "n": len(t_paid)},
        "search": {"count": len(searches),
                   "empty_rate_pct": round(100 * len(by_name["search_empty"]) / len(searches), 1) if searches else None,
                   "avg_shops_in_results": round(statistics.mean(e["props"].get("shops", 0) for e in searches), 2)
                   if searches else None,
                   "median_latency_ms": _q([e["props"].get("latency_ms", 0) for e in searches], .5),
                   "recent_queries": [e["props"].get("query") for e in searches[-15:]][::-1]},
        "comparison": {"count": len(by_name["offers_compared"]),
                       "avg_saving_rub": round(statistics.mean(savings), 2) if savings else None},
        "satisfaction": {"n": len(csat),
                         "csat_avg": round(statistics.mean(c["csat"] for c in csat), 2) if csat else None,
                         "reuse_avg": round(statistics.mean(c.get("reuse", 0) for c in csat), 2) if csat else None,
                         "relevance_avg": round(statistics.mean(rel), 2) if rel else None, "relevance_n": len(rel)},
        "recovery": {"payment_failed": len(by_name["payment_failed"]), "retries": len(by_name["recovery_retry"]),
                     "paid_after_failure": sum(s["recovered"] for s in per_shop.values())},
        "safety": {"mandate_blocked": len(by_name["mandate_blocked"]), "on_hold": len(by_name["order_on_hold"]),
                   "amount_mismatch_attempts": sum(v.count("mismatch") for v in att_by.values())},
        "shops": {"connected": sum(1 for s in shops if s["status"] == "active"),
                  "onboarding_ms": {"median": _q([float(x) for x in onboarding], .5), "n": len(onboarding)},
                  "connect_failed": len(by_name["shop_connect_failed"]),
                  "verify_runs": len(verify), "verify_passed": sum(1 for v in verify if v.get("passed")),
                  "import": [{"shop_id": s["shop_id"], "name": s["name"],
                              "stats": json.loads(s.get("import_stats_json") or "null")} for s in shops]},
        "per_shop": list(per_shop.values()),
        "per_channel": dict(per_channel),
        "turnover": {"yookassa_test_or_live": f"{real_paid}", "simulator": f"{sim_paid}",
                     "note": "Оборот симулятора — не платежи. Оборот ЮKassa в тестовом магазине — тестовые деньги."},
        "experiment": experiment_summary(),
        "extension": _extension(by_name),
    }


def _extension(by_name: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    checks = by_name["ext_price_checked"]
    count = lambda key, field: dict(Counter(e["props"].get(field) for e in by_name[key]))  # noqa: E731
    savings = [float(e["props"]["saving"]) for e in checks
               if e["props"].get("verdict") == "cheaper_in_prilavok" and e["props"].get("saving")]
    return {"checks": len(checks), "by_level": count("ext_price_checked", "level"),
            "by_verdict": count("ext_price_checked", "verdict"),
            "median_saving_found_rub": _q(savings, .5),
            "opened_prilavok": len(by_name["ext_opened_prilavok"]),
            "suggestions_clicked": count("suggestion_clicked", "source")}


def experiment_summary() -> dict[str, Any]:
    with connect() as conn:
        tasks = [dict(r) for r in conn.execute("SELECT * FROM experiment_tasks WHERE finished_at IS NOT NULL AND participant NOT LIKE 'test%'").fetchall()]
        link_ev = {r[0]: r[1] for r in conn.execute(
            "SELECT experiment_task_id, MIN(ts) FROM events WHERE name='payment_link_issued' AND experiment_task_id IS NOT NULL "
            "GROUP BY experiment_task_id").fetchall()}
        actions = {r[0]: r[1] for r in conn.execute(
            "SELECT experiment_task_id, COUNT(*) FROM events WHERE experiment_task_id IS NOT NULL AND name IN "
            "('query_submitted','offer_viewed','cart_added','compare_opened','payment_page_opened','checkout_created') "
            "GROUP BY experiment_task_id").fetchall()}
        cost = {}
        for r in conn.execute("SELECT experiment_task_id, props_json FROM events WHERE name='checkout_created' "
                              "AND experiment_task_id IS NOT NULL ORDER BY id").fetchall():
            cost[r[0]] = json.loads(r[1]).get("total")
    rows = []
    for t in tasks:
        rep = json.loads(t["report_json"] or "{}")
        rat = json.loads(t["ratings_json"] or "{}")
        if t["arm"] == "B":
            end = link_ev.get(t["id"]) or t["finished_at"]
            total = cost.get(t["id"])
            acts = actions.get(t["id"])
        else:
            end = t["finished_at"]
            total = (f"{Decimal(str(rep.get('price') or 0)) + Decimal(str(rep.get('delivery_cost') or 0))}"
                     if rep.get("price") else None)
            acts = rep.get("actions")
        rows.append({"id": t["id"], "participant": t["participant"], "arm": t["arm"], "task_id": t["task_id"],
                     "duration_s": round(end - t["started_at"], 1), "total_cost": total, "actions": acts,
                     "csat": rat.get("csat"), "reuse": rat.get("reuse"), "quality": rat.get("quality"),
                     "sites_visited": rep.get("sites_visited")})

    def agg(arm: str) -> dict[str, Any]:
        r = [x for x in rows if x["arm"] == arm]
        num = lambda k: [float(x[k]) for x in r if x.get(k) not in (None, "")]  # noqa: E731
        return {"n": len(r), "median_duration_s": _q(num("duration_s"), .5),
                "mean_total_cost": round(statistics.mean(num("total_cost")), 2) if num("total_cost") else None,
                "median_actions": _q(num("actions"), .5),
                "csat_avg": round(statistics.mean(num("csat")), 2) if num("csat") else None,
                "reuse_avg": round(statistics.mean(num("reuse")), 2) if num("reuse") else None,
                "quality_avg": round(statistics.mean(num("quality")), 2) if num("quality") else None}

    pairs: dict[str, dict[str, Any]] = defaultdict(dict)
    for x in rows:
        pairs[x["participant"]][x["arm"]] = x
    diffs = [p["A"]["duration_s"] - p["B"]["duration_s"] for p in pairs.values() if "A" in p and "B" in p]
    return {"tasks": EXPERIMENT_TASKS, "rows": rows, "A": agg("A"), "B": agg("B"),
            "paired": {"n_pairs": len(diffs), "median_time_saved_s": _q(diffs, .5)},
            "caveat": ("Пилот: при n < 15–20 пар — без выводов о значимости. Цены сравнимы, только если в Прилавке "
                       "подключены реальные магазины; на синтетических каталогах сравниваются время, действия и оценки.")}
