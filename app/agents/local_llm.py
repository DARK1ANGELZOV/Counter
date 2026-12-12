"""Local LLM backend (Ollama native /api/chat with tools).

Runs on the same server, no data leaves it. The same tools, the same mandate:
the model can only pick tools and arguments; amounts are computed server-side.
Small models get a compact, bounded context: system prompt + last N messages,
tool results truncated.
"""
from __future__ import annotations

import json
import time
from typing import Any

import httpx

from app.config import get_settings
from app.errors import NotConfigured
from app.mcp import tools

TOOL_RESULT_LIMIT = 4000
# On CPU the prompt is the cost: a small model gets the tools a buyer journey needs, not all of them.
LOCAL_TOOLS = ("find_offers", "compare_offers", "quote_delivery", "checkout", "payment_init", "payment_finish",
               "order_status", "explain_payment_failure", "watch_price", "plan_basket", "pc_build", "pc_check", "pick_by_specs",
               "buying_guide")
# Short descriptions for the small model (full ones go to Claude and MCP clients): fewer prompt tokens = faster on CPU
LOCAL_DESC = {
    "find_offers": "Поиск товаров во всех магазинах. query — что ищем; max_price — бюджет; near — город/район покупателя.",
    "compare_offers": "Сравнить выбранные предложения: итог с получением и характеристики (specs).",
    "quote_delivery": "Условия самовывоза и доставки магазина для offer_ids.",
    "checkout": "Оформить заказ в одном магазине: items [{offer_id, quantity}], fulfillment pickup|delivery, address для доставки, contact для чека — только от покупателя.",
    "payment_init": "Ссылка на оплату заказа: order_id и cart_hash ровно из checkout.",
    "payment_finish": "Проверить, оплачен ли заказ.",
    "order_status": "Состояние заказа.",
    "explain_payment_failure": "Почему не прошла оплата и что делать.",
    "watch_price": "Поручение: сообщить и подготовить заказ, когда цена станет не выше max_price.",
    "pc_build": "Собрать совместимый компьютер: budget, purpose games|work|office|universal. Проверки совместимости и итог из данных магазинов.",
    "pc_check": "Совместимы ли комплектующие: text — названия словами покупателя.",
    "pick_by_specs": "Лучший товар по характеристике: query — тип товара, criterion — «мощность», «вес», «время работы», «шум».",
    "buying_guide": "Как выбрать товар: topic. Общие принципы, не данные о товарах.",
    "plan_basket": "Комплект из нескольких РАЗНЫХ товаров: items [{query, quantity}], budget. Считает, в каких магазинах что брать, чтобы итог с доставкой был минимальным.",
}
OFFER_KEYS = ("shop_id", "shop_name", "offer_id", "name", "price", "oldprice", "discount_pct", "availability",
              "total_with_cheapest_fulfillment", "cheapest_fulfillment", "pickup_address", "pickup_distance_km")


def _bare(schema: Any) -> Any:
    """JSON schema without titles and long field descriptions (types, enums, limits and required stay)."""
    if isinstance(schema, dict):
        return {k: _bare(v) for k, v in schema.items() if k not in ("title", "description")}
    if isinstance(schema, list):
        return [_bare(x) for x in schema]
    return schema


def tool_defs() -> list[dict[str, Any]]:
    return [{"type": "function", "function": {"name": n, "description": LOCAL_DESC.get(n, tools.TOOLS[n][2]),
                                              "parameters": _bare(tools.schema(n))}}
            for n in LOCAL_TOOLS if n in tools.TOOLS]


def slim(obj: Any) -> Any:
    """Shorter tool results for the model: offers keep only buyer-relevant fields (UI still gets the full result)."""
    if isinstance(obj, list):
        return [slim(x) for x in obj]
    if not isinstance(obj, dict):
        return obj
    if "offer_id" in obj and "price" in obj and "name" in obj:
        out = {k: obj[k] for k in OFFER_KEYS if obj.get(k) is not None}
        # The seller's free text is NOT shown to the small model at all: it is the prompt-injection surface, and the
        # structured fields (name, price, stock, delivery) are what the buyer needs. Claude still gets it, marked untrusted.
        return out
    return {k: slim(v) for k, v in obj.items() if k not in ("note", "payment_attempts")}


_AVAIL: dict[str, tuple[float, bool]] = {}


def available() -> bool:
    """Model is pulled and Ollama answers. Cached for 15 s so page loads do not ping Ollama each time."""
    s = get_settings()
    if not s.local_model:
        return False
    hit = _AVAIL.get(s.local_model)
    if hit and time.monotonic() - hit[0] < 15:
        return hit[1]
    try:
        r = httpx.get(s.ollama_url.rstrip("/") + "/api/tags", timeout=2)
        names = {m.get("name") for m in r.json().get("models", [])} if r.status_code == 200 else set()
        ok = s.local_model in names or f"{s.local_model}:latest" in names
    except (httpx.HTTPError, ValueError):
        ok = False
    _AVAIL[s.local_model] = (time.monotonic(), ok)
    return ok


def compact(messages: list[dict[str, Any]], keep: int) -> list[dict[str, Any]]:
    """Last `keep` messages, never starting with an orphan tool result."""
    tail = messages[-keep:]
    while tail and tail[0].get("role") == "tool":
        tail = tail[1:]
    return tail


def call(system: str, messages: list[dict[str, Any]]) -> dict[str, Any]:
    s = get_settings()
    if not s.local_model:
        raise NotConfigured("Локальная модель не настроена: задайте PRILAVOK_LOCAL_MODEL")
    body: dict[str, Any] = {
        "model": s.local_model,
        "messages": [{"role": "system", "content": system}, *compact(messages, s.local_history)],
        "tools": tool_defs(),
        "stream": False,
        "keep_alive": "30m",
        "options": {"temperature": 0, "num_ctx": s.local_num_ctx, "seed": 7, "num_predict": s.local_max_out},
    }
    if s.local_think is not None:
        body["think"] = s.local_think
    t0 = time.monotonic()
    r = httpx.post(s.ollama_url.rstrip("/") + "/api/chat", json=body, timeout=s.local_timeout_s)
    r.raise_for_status()
    data = r.json()
    data["_ms"] = int((time.monotonic() - t0) * 1000)
    return data


def tool_message(name: str, out: dict[str, Any]) -> dict[str, Any]:
    text = json.dumps(slim(out), ensure_ascii=False, default=str, separators=(",", ":"))
    if len(text) > TOOL_RESULT_LIMIT:
        text = text[:TOOL_RESULT_LIMIT] + "…(обрезано)"
    return {"role": "tool", "tool_name": name, "content": text}
