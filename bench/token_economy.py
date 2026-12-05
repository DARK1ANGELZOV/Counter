"""Measured with the real tokenizer of our model (Ollama prompt_eval_count): tokens an AI agent reads per tool result,
before (pretty JSON as the MCP server returned it until 05.12.2026) and after (compact + «unchanged» by hash)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

from app.agents import buyer_agent
from app.analytics.events import TEST_TRAFFIC
from app.config import get_settings
from app.mcp import compact, tools

OUT = Path("docs/results/token_economy.json")


def tokens(text: str) -> int:
    s = get_settings()
    r = httpx.post(s.ollama_url.rstrip("/") + "/api/generate", timeout=120, json={
        "model": s.local_model, "prompt": text, "raw": True, "stream": False, "options": {"num_predict": 1}})
    return int(r.json()["prompt_eval_count"])


def main() -> None:
    TEST_TRAFFIC.set(True)
    buyer = buyer_agent.new_session("bench:e2e:tokens")["buyer_id"]
    find = tools.run("find_offers", {"query": "перфоратор", "limit_per_shop": 3}, buyer, "test")
    offers = [o for g in find["result"]["shops"] for o in g["offers"]][:3]
    cmp_ = tools.run("compare_offers", {"items": [{"shop_id": o["shop_id"], "offer_id": o["offer_id"]} for o in offers]}, buyer, "test")
    co = tools.run("checkout", {"shop_id": offers[0]["shop_id"], "items": [{"offer_id": offers[0]["offer_id"], "quantity": 1}],
                                "contact": "buyer@example.com"}, buyer, "test")
    st = tools.run("order_status", {"order_id": co["result"]["order_id"]}, buyer, "test")
    base = 0
    try:
        base = tokens("x") - 1
    except Exception:  # noqa: BLE001
        print("Ollama недоступна", file=sys.stderr)
        raise
    rows = []
    for name, out in (("find_offers «перфоратор»", find), ("compare_offers (3 товара)", cmp_), ("checkout", co), ("order_status", st)):
        before = json.dumps(out, ensure_ascii=False, default=str)
        after = compact.to_text(out)
        h = json.loads(after)["h"]
        same = compact.to_text(out, known_hash=h)
        rows.append({"tool": name, "chars_before": len(before), "chars_after": len(after),
                     "tokens_before": tokens(before) - base, "tokens_after": tokens(after) - base,
                     "tokens_unchanged": tokens(same) - base})
        print(rows[-1], flush=True)
    poll_before = rows[3]["tokens_before"] * 10
    poll_after = rows[3]["tokens_after"] + rows[3]["tokens_unchanged"] * 9
    res = {"model": get_settings().local_model, "rows": rows,
           "polling_10x_order_status": {"before": poll_before, "after": poll_after},
           "note": "Токены посчитаны токенизатором модели, которая работает у нас (Ollama prompt_eval_count). У Claude или "
                   "GigaChat абсолютные числа другие, но доля экономии близкая: экономится сам текст."}
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res["polling_10x_order_status"]))


if __name__ == "__main__":
    main()
