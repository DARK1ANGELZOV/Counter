"""YooKassa REST API v3 gateway (payment_mode = "yookassa_api"): the shop connects with its shopId and secret key.

It exposes the same tool contract as the MCP gateway (create_payment, get_payment, create_refund, get_refund,
get_receipts, create_invoice, get_invoice…), so orders, mandates, refunds and receipts work unchanged.

What the API adds over MCP: the buyer can choose the payment method on OUR side (`payment_method` →
payment_method_data): bank card, ЮMoney, SberPay, T-Pay, СБП. The YooKassa page then opens straight on that method
(SberPay / T-Pay hand over to the bank app, СБП shows a QR code). Which methods work is decided by the shop's contract
with YooKassa; a method the shop does not have is rejected by YooKassa and shown to the buyer as such.

Writes are never retried automatically; each write carries an Idempotence-Key derived from the attempt (description
holds the attempt number), so a repeated call of the same attempt cannot create a second payment.
"""
from __future__ import annotations

import hashlib
import time
from typing import Any

import httpx

from app.audit import logger as audit
from app.config import get_settings
from app.errors import UpstreamError, UpstreamTimeout

METHODS = {"bank_card": "Банковская карта", "yoo_money": "ЮMoney", "sberbank": "SberPay", "tinkoff_bank": "T-Pay", "sbp": "СБП"}
TOOLS = ["create_payment", "get_payment", "get_payments_list", "create_refund", "get_refund", "get_refunds_list",
         "get_receipts", "create_invoice", "get_invoice"]
TRANSPORT: httpx.BaseTransport | None = None   # tests put an httpx.MockTransport here; production uses the network
READ = {"me", "get_payment", "get_payments_list", "get_refund", "get_refunds_list", "get_receipts", "get_invoice"}


class YooKassaAPIGateway:
    source = "real"

    def __init__(self, shop_id: str, api_shop_id: str, secret: str, transport: httpx.BaseTransport | None = None) -> None:
        self.shop_id = shop_id
        self._auth = (api_shop_id, secret)
        self.url = get_settings().yookassa_api_url.rstrip("/")
        self._transport = transport or TRANSPORT

    def list_tools(self) -> list[dict[str, Any]]:
        return [{"name": n} for n in TOOLS]

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None, params: dict[str, Any] | None = None,
                 key: str | None = None) -> dict[str, Any]:
        headers = {"Idempotence-Key": key} if key else {}
        with httpx.Client(transport=self._transport, timeout=20, auth=self._auth) as c:
            r = c.request(method, self.url + path, json=body, params=params, headers=headers)
        try:
            data = r.json()
        except ValueError:
            data = {"text": r.text[:500]}
        if r.status_code >= 400:
            # YooKassa errors: {"type":"error","code":"invalid_request","description":"…","parameter":"…"}
            raise UpstreamError(f"API ЮKassa: {data.get('description') or data.get('code') or r.status_code}", upstream=data)
        return data if isinstance(data, dict) else {"items": data}

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        a = dict(arguments)
        t0 = time.monotonic()
        attempts = 2 if tool in READ else 1
        last: Exception | None = None
        for _ in range(attempts):
            try:
                res = self._dispatch(tool, a)
                audit.log(kind="yookassa_api", source=self.source, status="ok", shop_id=self.shop_id, tool=tool, args=a,
                          result=res, duration_ms=int((time.monotonic() - t0) * 1000))
                return res
            except httpx.TimeoutException:
                last = UpstreamTimeout(f"API ЮKassa: таймаут {tool}")
            except httpx.HTTPError as e:
                last = UpstreamError(f"API ЮKassa: {e}")
            except UpstreamError as e:
                audit.log(kind="yookassa_api", source=self.source, status="error", shop_id=self.shop_id, tool=tool, args=a,
                          result=e.details, duration_ms=int((time.monotonic() - t0) * 1000))
                raise
        audit.log(kind="yookassa_api", source=self.source, status="error", shop_id=self.shop_id, tool=tool, args=a,
                  result={"error": str(last)}, duration_ms=int((time.monotonic() - t0) * 1000))
        assert last is not None
        raise last

    def _dispatch(self, tool: str, a: dict[str, Any]) -> dict[str, Any]:
        key = hashlib.sha256(f"{self.shop_id}|{tool}|{a.get('description') or a.get('payment_id') or ''}".encode()).hexdigest()[:48]
        base = get_settings().public_base_url.rstrip("/")
        if tool == "create_payment":
            body: dict[str, Any] = {"amount": a["amount"], "description": a.get("description"), "capture": True}
            if a.get("receipt"):
                body["receipt"] = a["receipt"]
            if a.get("payment_method_id"):          # one-click with a saved card: no page
                body["payment_method_id"] = a["payment_method_id"]
            else:
                body["confirmation"] = {"type": "redirect", "return_url": f"{base}/?paid=1"}
                pm = a.get("payment_method")
                if pm:
                    if pm not in METHODS:
                        raise UpstreamError(f"Способ оплаты {pm} не поддерживается")
                    body["payment_method_data"] = {"type": pm}
            if a.get("save_payment_method"):
                body["save_payment_method"] = True
            res = self._request("POST", "/payments", body, key=key)
            if res.get("confirmation", {}).get("confirmation_url"):
                res["confirmation_url"] = res["confirmation"]["confirmation_url"]
            return res
        if tool == "me":   # shop settings: checks the key; may list the methods the contract has
            return self._request("GET", "/me")
        # the MCP contract names the object "id" (get_payment/get_refund/get_invoice); both spellings are accepted
        if tool == "get_payment":
            return self._request("GET", f"/payments/{a.get('id') or a['payment_id']}")
        if tool == "get_payments_list":
            return self._request("GET", "/payments", params={k: v for k, v in a.items() if v is not None})
        if tool == "create_refund":
            body = {k: a[k] for k in ("payment_id", "amount", "description", "receipt") if a.get(k) is not None}
            key = hashlib.sha256(f"{self.shop_id}|refund|{a['payment_id']}|{a.get('description', '')}|{a['amount']}".encode()).hexdigest()[:48]
            return self._request("POST", "/refunds", body, key=key)
        if tool == "get_refund":
            return self._request("GET", f"/refunds/{a.get('id') or a['refund_id']}")
        if tool == "get_refunds_list":
            return self._request("GET", "/refunds", params={k: v for k, v in a.items() if v is not None})
        if tool == "get_receipts":
            return self._request("GET", "/receipts", params={k: a[k] for k in ("payment_id", "refund_id") if a.get(k)})
        if tool == "create_invoice":
            return self._request("POST", "/invoices", a, key=key)
        if tool == "get_invoice":
            return self._request("GET", f"/invoices/{a.get('id') or a['invoice_id']}")
        raise UpstreamError(f"Инструмент {tool} не поддерживается шлюзом API")
