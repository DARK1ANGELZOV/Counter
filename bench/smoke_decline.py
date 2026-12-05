"""Browser smoke: declined card -> explanation -> retry -> paid (simulator)."""
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:18990"
OUT = "/opt/prilavok/docs/screens"
errors: list[str] = []
with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1440, "height": 900})
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "/", wait_until="networkidle")
    pg.fill("#msg", "Интерскол"); pg.press("#msg", "Enter")
    pg.wait_for_selector(".results .oc [data-act=add]")
    pg.locator(".results .oc [data-act=add]").first.click()
    pg.wait_for_selector("#cartCol [data-checkout]:not([disabled])")
    pg.click("#cartCol input[value=delivery]")
    pg.wait_for_selector("#cartCol [data-addr]")
    pg.fill("#cartCol [data-addr]", "Москва, ул. Тестовая, 1")
    pg.screenshot(path=f"{OUT}/v2_desktop_9_delivery.png")
    pg.click("#cartCol [data-checkout]")
    pg.wait_for_selector("#cartCol [data-pay]")
    print("order:", pg.inner_text("#cartCol .row.total"))
    for outcome, expect in (("insufficient_funds", "#cartCol [data-why]"), ("success", "#cartCol .callout.ok")):
        with ctx.expect_page() as newp:
            pg.click("#cartCol [data-pay]")
        pay = newp.value
        pay.wait_for_selector(f"button[value={outcome}]")
        pay.click(f"button[value={outcome}]"); pay.wait_for_timeout(500); pay.close()
        pg.wait_for_selector(expect, timeout=15000)
        if outcome != "success":
            pg.wait_for_function("!document.querySelector('#cartCol [data-why]').textContent.includes('Выясняю')", timeout=10000)
            print("why:", pg.inner_text("#cartCol [data-why]").replace("\n", " ")[:200])
            pg.screenshot(path=f"{OUT}/v2_desktop_10_declined.png")
    print("final:", pg.inner_text("#cartCol .callout.ok")[:80])
    b.close()
print("errors:", errors or "none")
