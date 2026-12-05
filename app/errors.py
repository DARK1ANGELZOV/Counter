"""Typed errors. Every tool returns {ok: false, error: {code, message}} built from these."""
from __future__ import annotations

from typing import Any


class PrilavokError(Exception):
    code = "INTERNAL"
    http_status = 400

    def __init__(self, message: str, **details: Any) -> None:
        super().__init__(message)
        self.message = message
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details:
            d["details"] = self.details
        return d


class ValidationFailed(PrilavokError):
    code = "VALIDATION_FAILED"


class NotFound(PrilavokError):
    code = "NOT_FOUND"
    http_status = 404


class AccessDenied(PrilavokError):
    code = "ACCESS_DENIED"
    http_status = 403


class MandateViolation(PrilavokError):
    code = "MANDATE_VIOLATION"
    http_status = 409


class PriceChanged(PrilavokError):
    code = "PRICE_CHANGED"
    http_status = 409


class OutOfStock(PrilavokError):
    code = "OUT_OF_STOCK"
    http_status = 409


class InvalidState(PrilavokError):
    code = "INVALID_STATE"
    http_status = 409


class PolicyBlocked(PrilavokError):
    code = "POLICY_BLOCKED"
    http_status = 403


class NeedsHumanApproval(PrilavokError):
    code = "NEEDS_HUMAN_APPROVAL"
    http_status = 409


class PaymentStateUnknown(PrilavokError):
    code = "PAYMENT_STATE_UNKNOWN"
    http_status = 409


class UpstreamError(PrilavokError):
    code = "UPSTREAM_ERROR"
    http_status = 502


class UpstreamTimeout(UpstreamError):
    code = "UPSTREAM_TIMEOUT"
    http_status = 504


class NotConfigured(PrilavokError):
    code = "NOT_CONFIGURED"
    http_status = 503
