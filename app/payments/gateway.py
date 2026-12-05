"""Payment gateways for a shop.

* YooKassaMCPGateway — REAL calls to the official YooKassa MCP server
  (Streamable HTTP, JSON-RPC 2.0) with the shop's own MCP token.
* SimulatorGateway — a local stand-in that mimics the same tool contract.
  It is ALWAYS labelled `source=simulator` in the audit log and UI and never
  pretends to be YooKassa.

Only tools that YooKassa MCP actually exposes are used:
create_payment, get_payment, get_payments_list, get_refund, get_refunds_list
(create_invoice/get_invoice are not used: unavailable in test shops).
There is no idempotence key and no return_url in MCP — duplicates are prevented
by our own attempt ledger (see payments/service.py).
"""
from __future__ import annotations

import json
import secrets
import time
from typing import Any, Protocol

import httpx

from app.audit import logger as audit
from app.config import get_settings
from app.db import connect, now
from app.errors import UpstreamError, UpstreamTimeout
from app.payments import mcp_economy as eco

PROTOCOL_VERSION = "2025-06-18"
READ_TOOLS = {"get_payment", "get_payments_list", "get_refund", "get_refunds_list", "get_invoice",
              "get_payments", "get_refunds", "get_receipts"}
# Public docs name the list tools get_payments_list / get_refunds_list; the hackathon server exposes
# get_payments / get_refunds. Our code uses the canonical (left) name; the gateway picks what the server has.
TOOL_ALIASES = {"get_payments_list": ("get_payments_list", "get_payments"),
                "get_refunds_list": ("get_refunds_list", "get_refunds")}
_SERVER_TOOLS: dict[str, set[str]] = {}


def canonical(name: str) -> str:
    for k, names in TOOL_ALIASES.items():
        if name in names:
            return k
    return name


class Gateway(Protocol):
    source: str

    def list_tools(self) -> list[dict[str, Any]]: ...
    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]: ...


def _parse_body(resp: httpx.Response) -> dict[str, Any]:
    ctype = resp.headers.get("content-type", "")
    text = resp.text
    if "text/event-stream" in ctype:
        last: dict[str, Any] | None = None
        for line in text.splitlines():
            if line.startswith("data:"):
                payload = line[5:].strip()
                if payload:
                    try:
                        msg = json.loads(payload)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(msg, dict) and ("result" in msg or "error" in msg):
                        last = msg
        if last is None:
            raise UpstreamError("MCP: пустой SSE-ответ")
        return last
    try:
        data = resp.json()
    except ValueError as e:
        raise UpstreamError(f"MCP: не JSON ответ (HTTP {resp.status_code})") from e
    if not isinstance(data, dict):
        raise UpstreamError("MCP: неожиданный формат ответа")
    return data


class _SessionExpired(Exception):
    """The MCP server forgot our session (HTTP 404): initialize again."""


class YooKassaMCPGateway:
    source = "real"

    def __init__(self, shop_id: str, token: str, gateway_id: str | None = None) -> None:
        s = get_settings()
        self.shop_id = shop_id
        self.url = s.yookassa_mcp_url
        self._token = token
        self._gateway_id = gateway_id
        self._timeout = s.mcp_timeout_s
        self._session_id: str | None = None
        self._next_id = 1

    def _headers(self) -> dict[str, str]:
        h = {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "MCP-Protocol-Version": PROTOCOL_VERSION,
        }
        if self._gateway_id:
            h["Mcp-Param-Gateway-Id"] = self._gateway_id
        if self._session_id:
            h["Mcp-Session-Id"] = self._session_id
        return h

    def _rpc(self, client: httpx.Client, method: str, params: dict[str, Any] | None, notify: bool = False) -> dict[str, Any]:
        body: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            body["params"] = params
        if not notify:
            body["id"] = self._next_id
            self._next_id += 1
        resp = client.post(self.url, headers=self._headers(), json=body)
        eco.count(self.shop_id, http_requests=1)
        if resp.status_code == 404 and self._session_id and method != "initialize":
            raise _SessionExpired()
        if resp.status_code in (401, 403):
            raise UpstreamError("MCP ЮKassa отклонил токен (401/403): токен отозван, истёк или неверен")
        if notify:
            return {}
        if resp.status_code >= 400:
            raise UpstreamError(f"MCP ЮKassa HTTP {resp.status_code}")
        sid = resp.headers.get("mcp-session-id")
        if sid:
            self._session_id = sid
        msg = _parse_body(resp)
        if "error" in msg:
            err = msg["error"] or {}
            raise UpstreamError(f"MCP ошибка {err.get('code')}: {err.get('message')}")
        result = msg.get("result")
        return result if isinstance(result, dict) else {}

    def _session(self, client: httpx.Client) -> None:
        self._session_id = None
        self._rpc(client, "initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "prilavok", "version": "0.1"},
        })
        self._rpc(client, "notifications/initialized", None, notify=True)

    def _with_session(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """Reuses one MCP session for ~10 min (saves 2 of 3 HTTP requests per call); re-initializes if it expired."""
        timeout = httpx.Timeout(self._timeout, connect=10.0)
        with httpx.Client(timeout=timeout) as client:
            cached = eco.session_get(self.url, self._token)
            if cached:
                # a stateless server (no Mcp-Session-Id, like the hackathon one) needs no initialize before each call
                self._session_id = None if cached == eco.STATELESS else cached
                try:
                    res = self._rpc(client, method, params)
                    eco.count(self.shop_id, sessions_reused=1)
                    return res
                except (_SessionExpired, UpstreamError) as e:
                    eco.session_put(self.url, self._token, None)
                    if isinstance(e, UpstreamError) and "HTTP 400" not in str(e):
                        raise
            self._session(client)
            eco.session_put(self.url, self._token, self._session_id or eco.STATELESS)
            return self._rpc(client, method, params)

    def list_tools(self) -> list[dict[str, Any]]:
        t0 = time.monotonic()
        try:
            res = self._with_session("tools/list", {})
        except httpx.TimeoutException as e:
            self._log("tools/list", {}, {"error": "timeout"}, "timeout", t0)
            raise UpstreamTimeout("MCP ЮKassa: таймаут tools/list") from e
        except (httpx.HTTPError, UpstreamError) as e:
            self._log("tools/list", {}, {"error": str(e)}, "error", t0)
            raise UpstreamError(f"MCP ЮKassa недоступен: {e}") from e
        tools = res.get("tools", [])
        _SERVER_TOOLS[self.url] = {t.get("name", "") for t in tools}
        self._log("tools/list", {}, {"tools": [t.get("name") for t in tools]}, "ok", t0)
        return tools

    def _resolve(self, tool: str) -> str:
        if tool not in TOOL_ALIASES:
            return tool
        names = _SERVER_TOOLS.get(self.url)
        if names is None:
            names = {t.get("name", "") for t in self.list_tools()}
            _SERVER_TOOLS[self.url] = names
        return next((n for n in TOOL_ALIASES[tool] if n in names), tool)

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        tool = self._resolve(tool)
        hit = eco.cache_get(self.shop_id, tool, arguments)
        if hit is not None:
            audit.log(kind="yookassa_mcp", source=self.source, status="cache", shop_id=self.shop_id,
                      tool=tool, args=arguments, result=hit, duration_ms=0)
            return hit
        attempts = 2 if tool in READ_TOOLS else 1  # NEVER auto-retry a write
        last_exc: Exception | None = None
        for _ in range(attempts):
            t0 = time.monotonic()
            try:
                res = self._with_session("tools/call", {"name": tool, "arguments": arguments})
            except httpx.TimeoutException:
                self._log(tool, arguments, {"error": "timeout"}, "timeout", t0)
                last_exc = UpstreamTimeout(f"MCP ЮKassa: таймаут {tool}")
                continue
            except (httpx.HTTPError, UpstreamError) as e:
                self._log(tool, arguments, {"error": str(e)}, "error", t0)
                last_exc = e if isinstance(e, UpstreamError) else UpstreamError(f"MCP ЮKassa: {e}")
                continue
            data = _tool_payload(res)
            eco.count(self.shop_id, tool_calls=1)
            if not res.get("isError"):
                eco.cache_put(self.shop_id, tool, arguments, data)
            status = "error" if res.get("isError") else "ok"
            self._log(tool, arguments, data, status, t0)
            if res.get("isError"):
                raise UpstreamError(f"MCP {tool} вернул ошибку", upstream=data)
            return data
        assert last_exc is not None
        raise last_exc

    def _log(self, tool: str, args: Any, result: Any, status: str, t0: float) -> None:
        audit.log(kind="yookassa_mcp", source=self.source, status=status, shop_id=self.shop_id,
                  tool=tool, args=args, result=result, duration_ms=int((time.monotonic() - t0) * 1000))


def _tool_payload(res: dict[str, Any]) -> dict[str, Any]:
    sc = res.get("structuredContent")
    if isinstance(sc, dict):
        return sc
    for block in res.get("content", []) or []:
        if block.get("type") == "text":
            try:
                parsed = json.loads(block.get("text", ""))
                if isinstance(parsed, dict):
                    return parsed
                return {"items": parsed}
            except json.JSONDecodeError:
                return {"text": block.get("text", "")}
    return {}


# ---------------------------------------------------------------- simulator

SIM_TOOLS = [
    {"name": "create_payment"}, {"name": "get_payment"}, {"name": "get_payments_list"},
    {"name": "create_refund"}, {"name": "get_refund"}, {"name": "get_refunds_list"},
]


class SimulatorGateway:
    """Local imitation of the YooKassa MCP tool contract. NOT a payment system."""

    source = "simulator"

    def __init__(self, shop_id: str) -> None:
        self.shop_id = shop_id

    def list_tools(self) -> list[dict[str, Any]]:
        audit.log(kind="yookassa_mcp", source=self.source, status="ok", shop_id=self.shop_id,
                  tool="tools/list", args={}, result={"tools": [t["name"] for t in SIM_TOOLS]}, duration_ms=0)
        return SIM_TOOLS

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        t0 = time.monotonic()
        result = self._dispatch(tool, arguments)
        audit.log(kind="yookassa_mcp", source=self.source, status="ok", shop_id=self.shop_id,
                  tool=tool, args=arguments, result=result, duration_ms=int((time.monotonic() - t0) * 1000))
        return result

    def _dispatch(self, tool: str, a: dict[str, Any]) -> dict[str, Any]:
        base = get_settings().public_base_url.rstrip("/")
        with connect() as conn:
            if tool == "create_payment":
                pid = "sim-" + secrets.token_hex(8)
                amount = a["amount"]
                conn.execute(
                    "INSERT INTO sim_payments VALUES (?,?,?,?,?,?,?,?)",
                    (pid, self.shop_id, amount["value"], amount["currency"], a.get("description", ""),
                     "pending", None, now()),
                )
                return _sim_obj(conn, pid, base)
            if tool == "get_payment":
                row = conn.execute("SELECT * FROM sim_payments WHERE payment_id=? AND shop_id=?",
                                   (a["id"], self.shop_id)).fetchone()
                if row is None:
                    raise UpstreamError("Платёж не найден в этом магазине")
                return _sim_obj(conn, a["id"], base)
            if tool == "get_payments_list":
                q = "SELECT payment_id FROM sim_payments WHERE shop_id=?"
                params: list[Any] = [self.shop_id]
                if a.get("status"):
                    q += " AND status=?"
                    params.append(a["status"])
                q += " ORDER BY created_at DESC LIMIT ?"
                params.append(int(a.get("limit", 100)))
                ids = [r[0] for r in conn.execute(q, params).fetchall()]
                return {"items": [_sim_obj(conn, i, base) for i in ids]}
            if tool == "create_refund":
                rid = "simref-" + secrets.token_hex(6)
                conn.execute("CREATE TABLE IF NOT EXISTS sim_refunds (refund_id TEXT PRIMARY KEY, payment_id TEXT, shop_id TEXT,"
                             " amount TEXT, description TEXT, status TEXT, created_at REAL)")
                conn.execute("INSERT INTO sim_refunds VALUES (?,?,?,?,?,?,?)", (rid, a["payment_id"], self.shop_id,
                             a["amount"]["value"], a.get("description", ""), "succeeded", now()))
                return {"id": rid, "payment_id": a["payment_id"], "status": "succeeded", "amount": a["amount"],
                        "description": a.get("description", "")}
            if tool in ("get_refund", "get_refunds_list"):
                conn.execute("CREATE TABLE IF NOT EXISTS sim_refunds (refund_id TEXT PRIMARY KEY, payment_id TEXT, shop_id TEXT,"
                             " amount TEXT, description TEXT, status TEXT, created_at REAL)")
                if tool == "get_refund":
                    r = conn.execute("SELECT * FROM sim_refunds WHERE refund_id=? AND shop_id=?", (a["id"], self.shop_id)).fetchone()
                    if r is None:
                        raise UpstreamError("Возврат не найден в этом магазине")
                    rows = [r]
                else:
                    rows = conn.execute("SELECT * FROM sim_refunds WHERE payment_id=? AND shop_id=?",
                                        (a.get("payment_id"), self.shop_id)).fetchall()
                objs = [{"id": r["refund_id"], "payment_id": r["payment_id"], "status": r["status"],
                         "amount": {"value": r["amount"], "currency": "RUB"}, "description": r["description"]} for r in rows]
                return objs[0] if tool == "get_refund" else {"items": objs}
            if tool == "get_receipts":
                return {"items": []}
        raise UpstreamError(f"Симулятор: инструмент {tool} не поддерживается")


def _sim_obj(conn: Any, pid: str, base: str) -> dict[str, Any]:
    r = conn.execute("SELECT * FROM sim_payments WHERE payment_id=?", (pid,)).fetchone()
    obj: dict[str, Any] = {
        "id": r["payment_id"], "status": r["status"],
        "amount": {"value": r["amount"], "currency": r["currency"]},
        "description": r["description"], "created_at": r["created_at"],
        "paid": r["status"] == "succeeded",
    }
    if r["status"] == "pending":
        obj["confirmation"] = {"type": "redirect", "confirmation_url": f"{base}/sim/checkout/{pid}"}
        obj["confirmation_url"] = f"{base}/sim/checkout/{pid}"
    return obj


def sim_complete(payment_id: str, outcome: str) -> None:
    """Called by the simulator checkout page (buyer action)."""
    status, reason = ("succeeded", None) if outcome == "success" else ("canceled", outcome)
    with connect() as conn:
        conn.execute("UPDATE sim_payments SET status=?, cancel_reason=? WHERE payment_id=? AND status='pending'",
                     (status, reason, payment_id))


def sim_cancel_reason(payment_id: str) -> str | None:
    with connect() as conn:
        r = conn.execute("SELECT cancel_reason FROM sim_payments WHERE payment_id=?", (payment_id,)).fetchone()
    return r[0] if r else None


def fetch_cancellation_via_api(api_shop_id: str, api_secret: str, payment_id: str) -> dict[str, Any] | None:
    """Optional read-only enrichment: MCP does not return cancellation_details.

    Uses YooKassa REST API GET /payments/{id} (read only). Marked kind=yookassa_api in audit.
    """
    s = get_settings()
    t0 = time.monotonic()
    try:
        r = httpx.get(f"{s.yookassa_api_url}/payments/{payment_id}", auth=(api_shop_id, api_secret), timeout=10)
        data = r.json() if r.status_code == 200 else None
    except httpx.HTTPError:
        data = None
    details = (data or {}).get("cancellation_details")
    audit.log(kind="yookassa_api", source="real", status="ok" if data else "error", tool="GET /payments/{id}",
              args={"id": payment_id}, result={"cancellation_details": details},
              duration_ms=int((time.monotonic() - t0) * 1000))
    return details if isinstance(details, dict) else None
