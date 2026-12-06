"""Need → product type: the step where a language model does what keyword search cannot.

Buyers describe a task («чем полить огород», «уши для бега»); shops name products («Шланг поливочный»,
«Наушники спортивные»). Full-text search over the buyer's words finds nothing or matches stray words.
Measured on the live catalog (bench/ai_value.py): a 4B model asked to search «in its own words» mostly
repeated the buyer's words and solved 6 of 17 such requests.

So the model gets a narrow, checkable job instead: pick, by number, which product types *that exist in
the connected catalogs* solve the task. Types are read from offer names in the shops' feeds («Перфоратор
Вихрь П-800» → «перфоратор»), so nothing is hard-coded per shop and the model cannot invent a product:
an answer outside the list is dropped. Search, prices and stock still come only from the catalog.

Runs only when the buyer's words name no product type the catalog has (or that search found nothing
for); a request that names a product is searched as is, without an extra model call.
"""
from __future__ import annotations

import re
import threading
import time
from typing import Any

import anthropic
import httpx

from app.audit import logger as audit
from app.config import get_settings
from app.db import connect

_ADJ = re.compile(r"(?:ый|ий|ой|ая|яя|ое|ее|ые|ие)$")
_STOP = {"набор"}
_PREP = {"для", "по", "без", "под", "с", "со", "из", "на", "от", "в", "к"}
_WORD = re.compile(r"[a-zа-яё][a-zа-яё\-]*", re.I)
_cache: dict[str, Any] = {"at": 0.0, "types": []}
_lock = threading.Lock()
TTL_S = 300.0
MAX_TYPES = 3

RESOLVE_SYSTEM = ("Ты сопоставляешь задачу покупателя с типами товаров из каталога. Ответь только номерами "
                  "типов, которые прямо решают задачу, через запятую, самый подходящий первым, не больше трёх. "
                  "Если ни один тип не решает задачу, ответь 0. Никаких других слов.")


def type_of(name: str) -> str | None:
    """Leading product phrase of an offer name: words before the brand or model («Коврик для йоги 6 мм» → «коврик для йоги»)."""
    words = name.split()
    out: list[str] = []
    for i, w in enumerate(words[:4]):
        if not _WORD.fullmatch(w) or (i > 0 and (w[0].isupper() or w.lower() in {"x", "х"})):
            break
        out.append(w.lower())
    return " ".join(out) or None


def product_types() -> list[str]:
    """Distinct product types of active shops' offers, most common first (cached for TTL_S)."""
    with _lock:
        if time.monotonic() - _cache["at"] < TTL_S and _cache["types"]:
            return list(_cache["types"])
    with connect() as conn:
        names = [r[0] for r in conn.execute("SELECT o.name FROM offers o JOIN shops s USING(shop_id) WHERE s.status='active'")]
    counts: dict[str, int] = {}
    for n in names:
        t = type_of(n)
        if t:
            counts[t] = counts.get(t, 0) + 1
    types = sorted(counts, key=lambda t: (-counts[t], t))
    with _lock:
        _cache.update(at=time.monotonic(), types=types)
    return types


def _stem(w: str) -> str:
    w = w.lower().replace("ё", "е")
    return w[:-2] if len(w) > 5 else w[:-1] if len(w) > 3 else w


def heads(t: str) -> list[str]:
    """Nouns of a type that a buyer would say («wi-fi роутер» → wi-fi, роутер; «коврик для йоги» → коврик)."""
    words: list[str] = []
    for w in t.split():
        if w in _PREP:  # «бур по бетону»: «бетону» is what it is for, not what it is
            break
        words.append(w)
    parts = [p for w in words for p in [w, *w.split("-")] if len(p) >= 3]
    return [p for p in dict.fromkeys(parts) if p not in _STOP and not _ADJ.search(p)]


def named_types(text: str, types: list[str]) -> list[str]:
    """Types the text names directly (by the stem of one of their nouns)."""
    words = [_stem(w) for w in _WORD.findall(text)]
    return [t for t in types if any(w.startswith(_stem(h)) or _stem(h).startswith(w) and len(w) >= 4
                                    for h in heads(t) for w in words)]


_CLAUSE = re.compile(r"[^,.;!?]+[,.;!?]?")
_HAVE = re.compile(r"(?<![а-яё])(?:есть|имеется|имею)(?![а-яё])(?!\s+ли(?![а-яё]))", re.I)
_LACK = re.compile(r"(?<![а-яё])(?:нет|нету|не\s+имею|не\s+имеется)(?![а-яё])", re.I)


def owned(text: str, types: list[str]) -> list[str]:
    """Types the buyer says they already have («перфоратор есть», «у меня есть дрель»): not what to look for.
    A question («есть ли перфоратор до 5000?») asks about stock, so it is not ownership."""
    out: list[str] = []
    for c in _CLAUSE.findall(text):
        if c.rstrip().endswith("?") or not _HAVE.search(c) or _LACK.search(c):
            continue
        out += [t for t in named_types(c, types) if t not in out]
    return out


def wanted_types(text: str, types: list[str]) -> list[str]:
    """Types the text names as something to buy: named, minus those the buyer already has."""
    have = set(owned(text, types))
    return [t for t in named_types(text, types) if t not in have]


def _ask(prompt: str) -> str:
    s = get_settings()
    from app.agents import buyer_agent  # provider choice lives there
    p = buyer_agent.provider()
    if p == "anthropic":
        c = anthropic.Anthropic(api_key=s.anthropic_api_key, timeout=30, max_retries=1)
        r = c.messages.create(model=s.anthropic_model, max_tokens=64, system=RESOLVE_SYSTEM,
                              messages=[{"role": "user", "content": prompt}])
        return "".join(b.text for b in r.content if b.type == "text")
    if p == "local":
        body = {"model": s.local_model, "stream": False, "think": False, "keep_alive": "30m",
                "messages": [{"role": "system", "content": RESOLVE_SYSTEM}, {"role": "user", "content": prompt}],
                # same num_ctx as the agent: a different one makes Ollama reload the model (~20 s on CPU)
                "options": {"temperature": 0, "seed": 7, "num_predict": 16, "num_ctx": s.local_num_ctx}}
        r2 = httpx.post(s.ollama_url.rstrip("/") + "/api/chat", json=body, timeout=60)
        r2.raise_for_status()
        return str((r2.json().get("message") or {}).get("content") or "")
    return ""


_memo: dict[tuple[str, tuple[str, ...]], list[str]] = {}


def resolve(task: str, types: list[str], actor: str = "") -> list[str]:
    """Product types (from `types` only) that solve the buyer's task; [] if none or the model is unavailable."""
    if not task.strip() or not types:
        return []
    key = (task.strip()[:300], tuple(types))
    if key in _memo:  # the same turn asks twice (search-first check, then the search itself)
        return list(_memo[key])
    prompt = f"Задача покупателя: «{task.strip()[:300]}»\nТипы товаров в каталоге:\n" + \
             "\n".join(f"{i}. {t}" for i, t in enumerate(types, 1))
    t0 = time.monotonic()
    try:
        raw = _ask(prompt)
    except (httpx.HTTPError, anthropic.APIError):
        raw = ""
    picked: list[str] = []
    for n in re.findall(r"\d+", raw):
        i = int(n)
        if 1 <= i <= len(types) and types[i - 1] not in picked:  # only types that exist: nothing invented
            picked.append(types[i - 1])
    picked = picked[:MAX_TYPES]
    if raw:
        if len(_memo) > 256:
            _memo.clear()
        _memo[key] = picked
    audit.log(kind="llm", source="need", status="ok" if picked else "none", actor=actor, tool="resolve_need",
              args={"task_len": len(task), "types": len(types)}, result={"picked": picked},
              duration_ms=int((time.monotonic() - t0) * 1000))
    return picked


def offers_of(result: dict[str, Any]) -> list[dict[str, Any]]:
    return sorted((o for g in result.get("shops", []) for o in g.get("offers", [])), key=lambda o: o.get("relevance_rank", 99))


def fits(result: dict[str, Any], types: list[str]) -> bool:
    """Search already shows an offer of a type the buyer named among the top 3."""
    return any(type_of(o["name"]) in types for o in offers_of(result)[:3])


def merge(results: list[dict[str, Any]], limit_per_shop: int) -> dict[str, Any]:
    """One find_offers-shaped result from several searches, in the order of the searches."""
    base = dict(results[0])
    groups: dict[str, dict[str, Any]] = {}
    seen: set[tuple[str, str]] = set()
    rank = 0
    for res in results:
        for o in offers_of(res):
            key = (o["shop_id"], o["offer_id"])
            if key in seen:
                continue
            seen.add(key)
            rank += 1
            g = groups.setdefault(o["shop_id"], {k: v for k, v in
                                                 next(x for x in res["shops"] if x["shop_id"] == o["shop_id"]).items()
                                                 if k != "offers"} | {"offers": []})
            if len(g["offers"]) < limit_per_shop:
                g["offers"].append(o | {"relevance_rank": rank})
    base["shops"] = sorted(groups.values(), key=lambda g: min(float(o["price"]) for o in g["offers"]))
    base["total_offers"] = sum(len(g["offers"]) for g in base["shops"])
    return base


_COMPARE = re.compile(r"\bили\b|что лучше|сравни|\bvs\b|чем отлича|какой выбрать", re.I)
_FILLER = re.compile(r"^(?:мне\s+)?(?:нужн[аоы]?|нужен|хочу|купи(?:ть)?|найди|подбери|ещё|еще)\s+", re.I)


def basket_from_text(text: str, types: list[str]) -> list[str]:
    """«Нужен перфоратор и бур по бетону к нему, всё до 9000» → ["перфоратор", "бур по бетону к нему"]: two or more
    parts, each naming a different product type of the catalog. Comparisons («перфоратор или дрель?») are not a basket."""
    if _COMPARE.search(text):
        return []
    t = re.sub(r"(?:,?\s*вс[её]\s+)?(?:до|не дороже)\s*\d[\d\s]*\s*(?:₽|руб\w*|р\.?|тыс\w*)?", " ", text, flags=re.I)
    parts = [_FILLER.sub("", x.strip().rstrip(".!?")) for x in re.split(r"\s*(?:,|;|\+|\sи\s)\s*", t)]
    parts = [x for x in parts if len(x) >= 3]
    named = [(x, need_heads) for x in parts if (need_heads := {h for ty in named_types(x, types) for h in heads(ty)[:1]})]
    distinct = {frozenset(h) for _, h in named}
    if len(named) < 2 or len(distinct) < 2:
        return []
    return [x for x, _ in named][:8]
