"""Shop subscriptions: trial, prices, one invoice per click, activation exactly once, isolation."""
from __future__ import annotations

from typing import Any

import pytest

from app.errors import ValidationFailed
from app.merchants import billing
from app.payments import gateway


def test_trial_then_paid_month(env: Any) -> None:
    s = billing.status("shop-a")
    assert s["status"] == "trial" and s["dialogs_limit"] == billing.TRIAL_DIALOGS and s["mode"] == "demo"
    co = billing.checkout("shop-a", "shop", "month")
    assert co["amount"] == "4490.00" and "/sim/checkout/bill-" in co["confirmation_url"]
    again = billing.checkout("shop-a", "shop", "month")
    assert again["invoice_id"] == co["invoice_id"] and again["reused"] is True        # a double click: same invoice
    assert billing.status("shop-a")["status"] == "trial"                              # not active before payment
    pid = co["confirmation_url"].rsplit("/", 1)[1]
    gateway.sim_complete(pid, "success")
    s = billing.status("shop-a")
    assert s["status"] == "active" and s["plan"] == "shop" and s["dialogs_limit"] == 2000
    first_until = s["paid_until"]
    billing.refresh("shop-a")
    assert billing.status("shop-a")["paid_until"] == first_until                     # applied exactly once
    assert billing.status("shop-b")["status"] == "trial"                             # other shops untouched


def test_year_price_and_extension(env: Any) -> None:
    assert billing.price("start", "year") == 1990 * 12 * 85 // 100
    co = billing.checkout("shop-b", "start", "month")
    gateway.sim_complete(co["confirmation_url"].rsplit("/", 1)[1], "success")
    until1 = billing.status("shop-b")["paid_until"]
    co2 = billing.checkout("shop-b", "start", "month")
    gateway.sim_complete(co2["confirmation_url"].rsplit("/", 1)[1], "success")
    assert billing.status("shop-b")["paid_until"] == pytest.approx(until1 + 30 * 86400, abs=5)  # extends, not resets


def test_declined_payment_does_not_activate(env: Any) -> None:
    co = billing.checkout("shop-a", "business", "month")
    gateway.sim_complete(co["confirmation_url"].rsplit("/", 1)[1], "insufficient_funds")
    s = billing.status("shop-a")
    assert s["status"] == "trial" and s["invoices"][0]["status"] == "canceled"


def test_bad_plan_rejected(env: Any) -> None:
    with pytest.raises(ValidationFailed):
        billing.checkout("shop-a", "free-forever", "month")
    with pytest.raises(ValidationFailed):
        billing.price("start", "week")
    assert [p["id"] for p in billing.plans_public()["plans"]] == ["start", "shop", "business"]


def test_dialogs_count_only_when_the_buyer_asked_and_never_the_demo(env: Any) -> None:
    from app.agents import buyer_agent
    from app.analytics import events as ev
    from app.merchants import cabinet
    opened = buyer_agent.new_session(scope_shop="shop-a")                       # widget opened, nothing asked
    asked = buyer_agent.new_session(scope_shop="shop-a")
    ev.track("search_performed", buyer_id=asked["buyer_id"], session_id=asked["session_id"], query="перфоратор")
    demo = buyer_agent.new_session("demo:abc", scope_shop="shop-a")              # the /business demo
    ev.track("search_performed", buyer_id=demo["buyer_id"], session_id=demo["session_id"], query="бур")
    assert billing.status("shop-a")["dialogs_used"] == 1
    assert cabinet.widget_stats("shop-a")["dialogs"] == 1
    assert opened["session_id"] != asked["session_id"]
