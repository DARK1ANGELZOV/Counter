"""FakeGateway: in-memory stand-in for one shop YooKassa MCP connection.

LOCAL TESTS AND BENCHMARKS ONLY. Never registered in the running app.
"""
from __future__ import annotations

import secrets
from typing import Any

from app.errors import UpstreamError, UpstreamTimeout


class FakeGateway:
    """In-memory stand-in for one shop's YooKassa MCP connection (tests only)."""

    source = "test"

    def __init__(self, shop_id: str) -> None:
        self.shop_id = shop_id
        self.payments: dict[str, dict[str, Any]] = {}
        self.created: list[dict[str, Any]] = []
        self.timeout_after_create = False
        self.tamper_amount: str | None = None
        self.refunds: dict[str, dict[str, Any]] = {}
        self.refund_calls: list[dict[str, Any]] = []
        self.timeout_after_refund = False
        self.refund_status = "succeeded"
        # YooKassa lists a new payment or refund with a delay: the lists omit the N newest items
        self.refunds_list_lag = 0
        self.payments_list_lag = 0
        self.invoices: dict[str, dict[str, Any]] = {}

    def list_tools(self) -> list[dict[str, Any]]:
        return [{"name": n} for n in ("create_payment", "get_payment", "get_payments_list", "create_invoice",
                                       "get_invoice", "create_refund", "get_refund", "get_refunds_list", "get_receipts")]

    def call(self, tool: str, a: dict[str, Any]) -> dict[str, Any]:
        if tool == "create_invoice":
            iid = f"in-{secrets.token_hex(17)}"[:39]
            inv = {"id": iid, "status": "pending", "amount": dict(a["amount"]), "url": f"https://invoice.test/{iid}",
                   "description": a.get("description"), "expires_at": a["expires_at"], "cart": a["cart"]}
            self.invoices[iid] = inv
            return dict(inv)
        if tool == "get_invoice":
            if a["id"] not in self.invoices:
                raise UpstreamError("invoice not found")
            return dict(self.invoices[a["id"]])
        if tool == "create_payment":
            pid = f"{self.shop_id}-{secrets.token_hex(4)}"
            amount = dict(a["amount"])
            if self.tamper_amount:
                amount["value"] = self.tamper_amount
            p = {"id": pid, "status": "pending", "amount": amount, "description": a["description"],
                 "confirmation_url": f"https://pay.test/{pid}", "created_at": "now", "receipt": a.get("receipt")}
            if a.get("payment_method_id"):  # autopayment: charged without a page
                p.update(status="succeeded", payment_method_id=a["payment_method_id"])
                p.pop("confirmation_url")
            if a.get("save_payment_method") == "required":
                p["save"] = True
            self.payments[pid] = p
            self.created.append(p)
            if self.timeout_after_create:
                self.timeout_after_create = False
                raise UpstreamTimeout("timeout after create")
            return dict(p)
        if tool == "get_payment":
            if a["id"] not in self.payments:
                raise UpstreamError("not found")
            return dict(self.payments[a["id"]])
        if tool == "get_payments_list":
            listed = list(self.payments.values())
            return {"items": listed[:len(listed) - self.payments_list_lag] if self.payments_list_lag else listed}
        if tool == "create_refund":
            if a["payment_id"] not in self.payments:
                raise UpstreamError("payment not found")
            rid = f"rf-{secrets.token_hex(4)}"
            r = {"id": rid, "payment_id": a["payment_id"], "status": self.refund_status, "amount": dict(a["amount"]),
                 "description": a.get("description", ""), "receipt": a.get("receipt")}
            self.refunds[rid] = r
            self.refund_calls.append(r)
            if self.timeout_after_refund:
                self.timeout_after_refund = False
                raise UpstreamTimeout("timeout after create_refund")
            return dict(r)
        if tool == "get_refund":
            if a["id"] not in self.refunds:
                raise UpstreamError("refund not found")
            return dict(self.refunds[a["id"]])
        if tool == "get_refunds_list":
            listed = [dict(r) for r in self.refunds.values() if r["payment_id"] == a.get("payment_id")]
            return {"items": listed[:len(listed) - self.refunds_list_lag] if self.refunds_list_lag else listed}
        if tool == "get_receipts" and a.get("refund_id"):
            rf = self.refunds.get(a["refund_id"])
            if not rf or not rf.get("receipt"):
                return {"items": []}
            return {"items": [{"id": "rr-" + rf["id"], "type": "refund", "status": "succeeded", "refund_id": rf["id"],
                               "items": rf["receipt"]["items"]}]}
        if tool == "get_receipts":
            pay = self.payments.get(a.get("payment_id", ""))
            if not pay or pay["status"] != "succeeded" or not pay.get("receipt"):
                return {"items": []}
            return {"items": [{"id": "r-" + pay["id"], "type": "payment", "status": "succeeded", "fiscal_document_number": "1"}]}
        raise UpstreamError(f"unsupported {tool}")

    def settle(self, pid: str, status: str) -> None:
        self.payments[pid]["status"] = status
        if status == "succeeded" and self.payments[pid].get("save"):
            self.payments[pid]["payment_method_id"] = "pm-" + pid

    def pay_invoice(self, iid: str) -> str:
        """The payer pays the invoice page: YooKassa creates a payment linked to the invoice."""
        inv = self.invoices[iid]
        pid = f"{self.shop_id}-inv-{secrets.token_hex(4)}"
        self.payments[pid] = {"id": pid, "status": "succeeded", "amount": dict(inv["amount"]),
                              "description": "Оплата по счёту", "created_at": "now"}
        inv.update(status="succeeded", payment_details={"id": pid, "status": "succeeded"})
        return pid
