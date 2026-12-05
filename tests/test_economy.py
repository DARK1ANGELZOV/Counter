"""Saving YooKassa MCP quota and agent tokens."""
from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.mcp import compact
from app.payments import gateway, mcp_economy


class FakeMCP:
    """Counts HTTP requests the gateway sends to the YooKassa MCP server."""

    def __init__(self, status: str = "succeeded") -> None:
        self.requests: list[str] = []
        self.status = status
        self.expire_next = False

    def handler(self, req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        self.requests.append(body["method"])
        if self.expire_next and body["method"] != "initialize" and req.headers.get("mcp-session-id"):
            self.expire_next = False
            return httpx.Response(404)
        if body["method"] == "notifications/initialized":
            return httpx.Response(202)
        if body["method"] == "initialize":
            return httpx.Response(200, headers={"mcp-session-id": f"s{len(self.requests)}"},
                                  json={"jsonrpc": "2.0", "id": body["id"], "result": {}})
        args = body["params"]["arguments"]
        res = {"id": args.get("id", "new"), "status": self.status, "amount": {"value": "10.00", "currency": "RUB"}}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": {"structuredContent": res}})


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch, env: Any) -> FakeMCP:
    f = FakeMCP()
    real = httpx.Client

    def client(*a: Any, **kw: Any) -> httpx.Client:
        kw["transport"] = httpx.MockTransport(f.handler)
        return real(*a, **kw)
    monkeypatch.setattr(gateway.httpx, "Client", client)
    mcp_economy._sessions.clear()
    mcp_economy._cache.clear()
    return f


def test_one_session_for_many_calls_and_final_status_is_cached(fake: FakeMCP) -> None:
    gw = gateway.YooKassaMCPGateway("eco-shop", "tok")
    for _ in range(3):
        assert gw.call("get_payment", {"id": "p1"})["status"] == "succeeded"
    gw.call("get_payment", {"id": "p2"})
    # before: 4 calls × 3 HTTP requests = 12; now: initialize + initialized + p1 + p2 = 4
    assert fake.requests == ["initialize", "notifications/initialized", "tools/call", "tools/call"]
    st = mcp_economy.stats()["total"]
    assert st["cache_hits"] == 2 and st["http_requests"] == 4 and st["saved_http_requests"] == 8


def test_pending_status_is_never_cached_and_writes_are_never_cached(fake: FakeMCP) -> None:
    fake.status = "pending"
    gw = gateway.YooKassaMCPGateway("eco-shop", "tok")
    gw.call("get_payment", {"id": "p1"})
    gw.call("get_payment", {"id": "p1"})  # right after payment the buyer must see the fresh status
    assert fake.requests.count("tools/call") == 2
    gw.call("create_payment", {"amount": {"value": "10.00", "currency": "RUB"}, "description": "x"})
    gw.call("create_payment", {"amount": {"value": "10.00", "currency": "RUB"}, "description": "x"})
    assert fake.requests.count("tools/call") == 4  # two writes = two real calls


def test_expired_session_is_reinitialized(fake: FakeMCP) -> None:
    gw = gateway.YooKassaMCPGateway("eco-shop", "tok")
    gw.call("get_payment", {"id": "p1"})
    fake.expire_next = True
    assert gw.call("get_payment", {"id": "p2"})["id"] == "p2"
    assert fake.requests.count("initialize") == 2


def test_compact_result_and_unchanged_by_hash() -> None:
    out = {"ok": True, "result": {"order_id": "PR-1", "status": "paid", "total": "6490.00", "hold_reason": None,
                                  "payment_attempts": [], "untrusted_description": "д" * 500}}
    full = json.dumps(out, ensure_ascii=True, default=str)
    text = compact.to_text(out)
    d = json.loads(text)
    assert d["result"]["total"] == "6490.00" and "hold_reason" not in d["result"] and len(d["result"]["untrusted_description"]) == 161
    assert len(text) < len(full) / 3
    again = compact.to_text(out, known_hash=d["h"])
    assert json.loads(again) == {"ok": True, "unchanged": True, "h": d["h"]}
    out["result"]["status"] = "refunded"
    assert "unchanged" not in json.loads(compact.to_text(out, known_hash=d["h"]))


def test_stateless_server_is_called_without_initialize(fake: FakeMCP, monkeypatch: pytest.MonkeyPatch) -> None:
    real = fake.handler

    def no_session(req: httpx.Request) -> httpx.Response:
        r = real(req)
        r.headers.pop("mcp-session-id", None)
        return r
    monkeypatch.setattr(fake, "handler", no_session)
    gw = gateway.YooKassaMCPGateway("eco-shop", "tok")
    for i in range(3):
        gw.call("get_payment", {"id": f"p{i}"})
    assert fake.requests == ["initialize", "notifications/initialized", "tools/call", "tools/call", "tools/call"]
