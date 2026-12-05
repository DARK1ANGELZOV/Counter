"""MCP endpoint: arguments outside the tool schema are rejected explicitly (the SDK would drop them silently)."""
from __future__ import annotations

import json
from typing import Any

import pytest

pytest.importorskip("mcp.server.mcpserver")

from app import db  # noqa: E402
from app.mcp import merchant_server as ms  # noqa: E402


def call(args: dict[str, Any], name: str = "checkout") -> bytes:
    return json.dumps({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": name, "arguments": args}}).encode()


def test_extra_amount_is_rejected_and_nothing_is_created(env: Any) -> None:
    out = ms._strict_arguments(call({"shop_id": "shop-a", "items": [{"offer_id": "a1", "quantity": 1}], "total": "1"}),
                               {"x-buyer-ref": "t"})
    assert out is not None
    msg = json.loads(out)
    assert msg["id"] == 7 and msg["result"]["isError"] is True
    inner = json.loads(msg["result"]["content"][0]["text"])
    assert inner["error"]["code"] == "INVALID_ARGUMENTS"
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0


def test_valid_call_passes_through(env: Any) -> None:
    assert ms._strict_arguments(call({"shop_id": "shop-a", "items": [{"offer_id": "a1", "quantity": 1}]}), {}) is None
    assert ms._strict_arguments(b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}', {}) is None
    assert ms._strict_arguments(b"not json", {}) is None
