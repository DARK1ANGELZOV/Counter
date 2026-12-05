"""Browser smoke test of the merchant page: operator key, failed connect, isolation verify."""
import os

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:18990"
OUT = "/opt/prilavok/docs/screens"
TOKEN = os.environ["PRILAVOK_ADMIN_TOKEN"]
errors: list[str] = []

with sync_playwright() as p:
    b = p.chromium.launch()
    for label, vp in (("desktop", {"width": 1440, "height": 900}), ("mobile", {"width": 390, "height": 844})):
        pg = b.new_page(viewport=vp)
        pg.on("pageerror", lambda e: errors.append(f"{label} pageerror: {e}"))
        pg.on("console", lambda m: errors.append(f"{label} console: {m.text}") if m.type == "error" else None)
        pg.goto(BASE + "/merchant", wait_until="networkidle")
        pg.screenshot(path=f"{OUT}/v2_{label}_m1_wizard.png")
        pg.click("#tokBtn"); pg.wait_for_timeout(400)
        pg.fill("#f_admin", TOKEN); pg.click("#tokSave"); pg.wait_for_timeout(600)
        assert pg.locator("#tokBtn .pi.ok").count() == 1, "token not accepted"
        pg.fill("#f_name", "Проверка ошибки")
        pg.fill("#f_feed", BASE.replace("127.0.0.1", "localhost") + "/demo-feeds/does-not-exist.yml")
        pg.click("[data-pane='1'] [data-next='2']")
        pg.check("input[value=simulator]")
        pg.click("[data-pane='2'] [data-next='3']")
        pg.click("#connectBtn")
        pg.wait_for_selector("#connectOut .callout.err", timeout=20000)
        print(label, "connect error:", pg.inner_text("#connectOut .callout.err")[:160].replace("\n", " "))
        print(label, "checks shown:", pg.locator("#connectOut .chk li").count())
        pg.screenshot(path=f"{OUT}/v2_{label}_m2_error.png")
        pg.locator(".shop [data-verify]").first.click()
        pg.wait_for_selector(".shop [data-vout] .callout", timeout=30000)
        print(label, "verify:", pg.inner_text(".shop [data-vout] .callout").replace("\n", " "))
        pg.locator(".shop").first.scroll_into_view_if_needed()
        pg.screenshot(path=f"{OUT}/v2_{label}_m3_shop.png", full_page=label == "desktop")
        pg.close()
    b.close()
print("errors:", errors or "none")
