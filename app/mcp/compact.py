"""Fewer tokens for AI agents: compact tool results and «unchanged» answers by result hash.

An agent (Claude, GigaChat, a local model, any MCP client) pays for every token of a tool result it reads.
- compact(): no empty fields, no spaces in JSON, Cyrillic as is (not escaped as 6 characters per letter),
  shop descriptions shortened (they are untrusted text anyway).
- Every result carries "h" — a short hash of its content. An agent that polls (order status, returns, the same
  search again) passes known_hash=h and, if nothing changed, gets {"unchanged":true,"h":…} instead of the whole result.
Nothing about money is cut: amounts, statuses, ids and links are always kept.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

DESC_MAX = 160


def compact(obj: Any) -> Any:
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            v = compact(v)
            if v is None or v == "" or v == [] or v == {}:
                continue
            if k == "untrusted_description" and isinstance(v, str) and len(v) > DESC_MAX:
                v = v[:DESC_MAX] + "…"
            out[k] = v
        return out
    if isinstance(obj, list):
        return [compact(x) for x in obj]
    return obj


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str, separators=(",", ":"))


def result_hash(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:10]


def to_text(out: dict[str, Any], known_hash: str | None = None) -> str:
    c = compact(out)
    h = result_hash(c)
    if known_hash and known_hash == h:
        return dumps({"ok": True, "unchanged": True, "h": h})
    if isinstance(c, dict):
        c["h"] = h
    return dumps(c)
