"""Deterministic fact check for the buyer agent's replies.

The agent may only state numbers (prices, totals, delivery costs, quantities over
the noise floor) that appeared in tool results or in the buyer's own messages.
Anything else is "ungrounded": the agent is asked to rewrite once, and if it
still invents numbers the reply is shown with an explicit warning.

This is a guard against hallucinated prices — it does not judge wording.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

# 9 990 ₽ · 9990 · 9 990,50 · 12980.00 · 1–2 (days are below the floor and ignored) · 9,990 ₽ (English replies)
_NUM = re.compile(r"(?<![\w.,])(\d{1,3}(?:[   ,]\d{3})+|\d+)(?:[.,](\d{1,2}))?(?![\d])")
FLOOR = Decimal("100")  # small numbers (days, quantities, ratings, percents) are not price claims


def _norm(int_part: str, frac: str | None) -> Decimal | None:
    try:
        v = Decimal(re.sub(r"[   ,]", "", int_part) + ("." + frac if frac else ""))
    except InvalidOperation:
        return None
    return v.quantize(Decimal("0.01"))


def numbers_in_text(text: str) -> set[Decimal]:
    out = set()
    for m in _NUM.finditer(text or ""):
        v = _norm(m.group(1), m.group(2))
        if v is not None and v >= FLOOR:
            out.add(v)
    return out


def numbers_in_data(obj: Any, acc: set[Decimal] | None = None) -> set[Decimal]:
    acc = set() if acc is None else acc
    if isinstance(obj, bool) or obj is None:
        return acc
    if isinstance(obj, (int, float)):
        try:
            acc.add(Decimal(str(obj)).quantize(Decimal("0.01")))
        except InvalidOperation:
            pass
    elif isinstance(obj, str):
        try:
            acc.add(Decimal(obj.strip()).quantize(Decimal("0.01")))
        except (InvalidOperation, ValueError):
            acc |= numbers_in_text(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            numbers_in_data(v, acc)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            numbers_in_data(v, acc)
    return acc


def evidence(transcript: list[dict[str, Any]]) -> set[Decimal]:
    """Every number the agent is allowed to repeat: tool results + buyer messages."""
    ev: set[Decimal] = set()
    for e in transcript:
        if e.get("type") == "tool":
            numbers_in_data(e.get("result"), ev)
            numbers_in_data(e.get("args"), ev)
        elif e.get("type") == "user":
            ev |= numbers_in_text(e.get("text", ""))
    # Totals come from checkout; only a difference or a sum of two evidence numbers is accepted as
    # derived (see derived()), so "дешевле на 300 ₽" is fine and an invented price is not.
    return ev


def derived(ev: set[Decimal]) -> set[Decimal]:
    """Simple verifiable arithmetic on tool numbers: a difference («дешевле на 300 ₽») or a sum
    (price + delivery) of two numbers that both came from the tools or the buyer."""
    vals = sorted(ev)[:200]
    out: set[Decimal] = set()
    for i, a in enumerate(vals):
        for b in vals[i + 1:]:
            out.add(b - a)
            out.add(a + b)
    return {x for x in out if x >= FLOOR}


def ungrounded(text: str, transcript: list[dict[str, Any]]) -> list[str]:
    ev = evidence(transcript)
    claims = numbers_in_text(text)
    bad = [n for n in claims if n not in ev]
    if bad:
        extra = derived(ev)
        bad = [n for n in bad if n not in extra]
    return [f"{n.normalize():f}" for n in sorted(bad)]
