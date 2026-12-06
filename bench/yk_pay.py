"""Pay on the REAL YooKassa payment page (test shop) with a test card, like a person in a browser.

Test cards are from https://yookassa.ru/developers/payment-acceptance/testing-and-going-live/testing
(test shops only: no money moves). The page's own behaviour, observed on 05.12.2026:
 * a declined card does NOT cancel the payment: the page says why (e.g. «Не хватает денег») and offers to
   pay again with another card; the payment stays `pending`;
 * a successful payment ends on …/checkout/payments/v2/success with «Успешно».
"""
from __future__ import annotations

import re
from typing import Any

CARDS = {
    "success": "4111111111111111",          # Visa, no 3-D Secure
    "success_3ds": "5555555555554477",      # Mastercard, 3-D Secure requested
    "recurring": "5555555555554444",        # Mastercard, no 3-D Secure: for saving the card (autopayments)
    "insufficient_funds": "5555555555554600",
    "card_expired": "5555555555554543",
    "fraud_suspected": "5555555555554568",
}
DECLINE_TEXT = {"insufficient_funds": "Не хватает денег"}


def _text(pg: Any) -> str:
    return re.sub(r"\s+", " ", pg.inner_text("body"))  # the page uses non-breaking spaces («Не хватает денег»)


def is_yookassa(url: str) -> bool:
    return "yoomoney.ru/checkout" in url or "yookassa.ru/checkout" in url


def pay_on_page(pg: Any, outcome: str, timeout_s: int = 60) -> dict[str, Any]:
    """`pg` is a Playwright page already on the YooKassa confirmation URL. Returns what the page showed."""
    pg.wait_for_load_state("networkidle", timeout=60000)
    if "Вам выставили счёт" in _text(pg):  # invoice page (create_invoice): «К оплате — N ₽» leads to the payment page
        pg.locator("button[data-qa=submit]").first.click()  # «К оплате — N ₽» (text uses non-breaking spaces)
        pg.wait_for_url(re.compile(r"checkout"), timeout=60000)
        pg.wait_for_load_state("networkidle", timeout=60000)
    if pg.locator("input[name=card-number]").count() == 0:
        pg.get_by_text(re.compile(r"^(Банковская карта|Bank card)$")).first.click()
    pg.wait_for_selector("input[name=card-number]", timeout=30000)
    pg.fill("input[name=card-number]", CARDS[outcome])
    pg.fill("input[name=expiry-month]", "12")
    pg.fill("input[name=expiry-year]", "30")
    pg.fill("input[name=security-code]", "123")
    pg.locator("button").filter(has_text=re.compile(r"Заплатить|Pay")).first.click()
    three_ds = False
    for sec in range(timeout_s):
        pg.wait_for_timeout(1000)
        body = _text(pg)
        # the test page sometimes ignores the first click and keeps showing the filled form: press it once more
        # (same payment object, so this cannot charge twice)
        if sec == 25 and pg.locator("input[name=card-number]").first.is_visible():
            pay = pg.locator("button").filter(has_text=re.compile(r"Заплатить|Pay")).first
            if pay.is_visible() and pay.is_enabled():
                pay.click()
        if "/success" in pg.url and "Успешно" in body:
            return {"result": "success", "three_ds": three_ds, "text": body[:400]}
        if outcome in DECLINE_TEXT and DECLINE_TEXT[outcome] in body:
            return {"result": "declined", "three_ds": three_ds, "text": body[:400]}
        # 3-D Secure test page: «any numbers» are accepted as the code
        code = pg.locator("input[type=text], input[type=password], input[type=tel]").filter(has_not=pg.locator("[name=card-number]"))
        if "/bankcard" not in pg.url and "/success" not in pg.url and code.count() and not three_ds:
            three_ds = True
            code.first.fill("12345")
            btn = pg.locator("button[type=submit], button:has-text('Подтвердить'), button:has-text('Отправить'), input[type=submit]")
            if btn.count():
                btn.first.click()
    return {"result": "timeout", "three_ds": three_ds, "text": _text(pg)[:400], "url": pg.url}


def pay_url(url: str, outcome: str, screenshot: str | None = None, browser: Any = None) -> dict[str, Any]:
    """Pay in a fresh context of `browser` (reuse inside a running Playwright), or start one."""
    def _go(b: Any) -> dict[str, Any]:
        ctx = b.new_context(viewport={"width": 1280, "height": 900}, locale="ru-RU")
        pg = ctx.new_page()
        pg.goto(url, wait_until="networkidle", timeout=60000)
        res = pay_on_page(pg, outcome)
        if screenshot:
            pg.screenshot(path=screenshot, full_page=True)
        ctx.close()
        return res
    if browser is not None:
        return _go(browser)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            return _go(b)
        finally:
            b.close()
