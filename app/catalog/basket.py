"""Basket planner: several items, many shops — where to buy what so that the TOTAL with delivery is lowest.

The trade-off a person would think through: item A is cheaper in shop 1, item B in shop 2, but every shop charges its
own delivery (or needs its own trip to a pickup point). The planner enumerates every set of shops (≤ 6 shops → ≤ 63
sets), puts each item into the cheapest shop of the set, adds each shop's cheapest way to get the order, and picks the
cheapest plan. It also reports the plan with the fewest shops and what the split saves — numbers only from the feeds.
The agent explains the plan; the arithmetic is code, not the model.
"""
from __future__ import annotations

from decimal import Decimal
from itertools import combinations
from typing import Any

from app.catalog import search as catalog
from app.errors import ValidationFailed

MAX_ITEMS = 8


def _fulfillment_cost(offer: dict[str, Any], mode: str) -> tuple[Decimal, str] | None:
    """Per-order cost of getting this shop's order: pickup / delivery / whichever is cheaper (from the feed)."""
    f = offer.get("fulfillment") or {}
    opts = []
    for kind in ("pickup", "delivery"):
        o = f.get(kind) or {}
        if o.get("available") and (mode == "any" or mode == kind):
            opts.append((Decimal(str(o.get("cost") or "0")), kind))
    return min(opts) if opts else None


def plan(items: list[dict[str, Any]], budget: Decimal | None = None, fulfillment: str = "any",
         shop_id: str | None = None) -> dict[str, Any]:
    if not 1 <= len(items) <= MAX_ITEMS:
        raise ValidationFailed(f"От 1 до {MAX_ITEMS} позиций в одном плане")
    # candidates: for every item, the most relevant in-stock offer of every shop
    cand: list[dict[str, dict[str, Any]]] = []
    missing = []
    for it in items:
        q = str(it.get("query") or "").strip()
        qty = int(it.get("quantity") or 1)
        best_per_shop: dict[str, dict[str, Any]] = {}
        for h in catalog.search(q, shop_id=shop_id, in_stock_only=True, limit=30):
            if h["shop_id"] not in best_per_shop:
                best_per_shop[h["shop_id"]] = h | {"quantity": qty, "query": q}
        if not best_per_shop:
            missing.append(q)
        cand.append(best_per_shop)
    if missing:
        return {"ok_plan": False, "missing": missing,
                "note": "Этих позиций нет в наличии ни в одном подключённом магазине: " + ", ".join(missing)}

    shops = sorted({s for c in cand for s in c})
    plans: list[dict[str, Any]] = []
    for k in range(1, len(shops) + 1):
        for subset in combinations(shops, k):
            assign = []
            for c in cand:
                options = [c[s] for s in subset if s in c]
                if not options:
                    break
                assign.append(min(options, key=lambda o: Decimal(str(o["price"]))))
            else:
                used = sorted({o["shop_id"] for o in assign})
                if len(used) != len(subset):  # a shop with nothing assigned is a worse duplicate of a smaller set
                    continue
                groups, total, ok = [], Decimal("0"), True
                for s in used:
                    lines = [o for o in assign if o["shop_id"] == s]
                    fc = _fulfillment_cost(lines[0], fulfillment)
                    if fc is None:
                        ok = False
                        break
                    sub = sum(Decimal(str(o["price"])) * o["quantity"] for o in lines)
                    groups.append({"shop_id": s, "shop_name": lines[0]["shop_name"], "fulfillment": fc[1],
                                   "fulfillment_cost": f"{fc[0]:.2f}", "subtotal": f"{sub:.2f}", "total": f"{sub + fc[0]:.2f}",
                                   "pickup_address": (lines[0].get("fulfillment") or {}).get("pickup", {}).get("address"),
                                   "items": [{"query": o["query"], "offer_id": o["offer_id"], "name": o["name"],
                                              "price": str(o["price"]), "quantity": o["quantity"]} for o in lines]})
                    total += sub + fc[0]
                if ok:
                    plans.append({"total": total, "shops": len(used), "groups": groups})
    if not plans:
        return {"ok_plan": False, "note": "Нет плана, где все позиции можно получить выбранным способом"}
    plans.sort(key=lambda p: (p["total"], p["shops"]))
    best = plans[0]
    best_total: Decimal = best["total"]
    fewest = min(plans, key=lambda p: (p["shops"], p["total"]))
    naive_items = sum(min(Decimal(str(o["price"])) * o["quantity"] for o in c.values()) for c in cand)
    out: dict[str, Any] = {
        "ok_plan": True,
        "best": {"total": f"{best['total']:.2f}", "shops": best["shops"], "groups": best["groups"]},
        "plans_considered": len(plans),
        "cheapest_items_only": f"{naive_items:.2f}",
        "note": "Итог = товары + самый дешёвый способ получения в каждом магазине (по данным фидов). Каждый магазин — "
                "отдельный заказ и отдельная оплата через его ЮKassa.",
    }
    if fewest is not best:
        out["fewest_shops"] = {"total": f"{fewest['total']:.2f}", "shops": fewest["shops"], "groups": fewest["groups"],
                               "extra_vs_best": f"{fewest['total'] - best_total:.2f}"}
    if budget is not None:
        out["budget"] = f"{budget:.2f}"
        out["fits_budget"] = best_total <= budget
        if not out["fits_budget"]:
            out["over_budget_by"] = f"{best_total - budget:.2f}"
    return out
