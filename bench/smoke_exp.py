"""Browser smoke test: experiment arm B (via Prilavok) and arm A (self-reported), then /lab renders."""
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:18990"
OUT = "/opt/prilavok/docs/screens"
errors: list[str] = []

with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1440, "height": 900})
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    pg.on("console", lambda m: errors.append(f"console: {m.text}") if m.type == "error" else None)
    # arm B
    pg.goto(BASE + "/experiment", wait_until="networkidle")
    pg.fill("#pid", "test-02")
    assert pg.locator("input[name=arm][value=B]").is_checked(), "even participant should start with B"
    pg.screenshot(path=f"{OUT}/v2_desktop_x1_setup.png")
    pg.click("#start")
    pg.wait_for_url(BASE + "/")
    pg.wait_for_selector("#expBanner:not([hidden])")
    pg.fill("#msg", "перфоратор до 10 000"); pg.press("#msg", "Enter")
    pg.wait_for_selector(".results .oc [data-act=add]")
    pg.locator(".results .oc [data-act=add]").first.click()
    pg.wait_for_selector("#cartCol [data-checkout]:not([disabled])")
    pg.click("#cartCol [data-checkout]")
    pg.wait_for_selector("#cartCol [data-pay]")
    with ctx.expect_page() as newp:
        pg.click("#cartCol [data-pay]")
    newp.value.close()
    pg.wait_for_selector("#cartCol .callout.info")
    pg.screenshot(path=f"{OUT}/v2_desktop_x2_armB.png")
    pg.click("#expBanner a")
    pg.wait_for_selector("#save")
    for k in ("quality", "csat", "reuse"):
        pg.click(f".rate[data-key={k}] button[data-v='4']")
    pg.click("#save")
    pg.wait_for_selector("#again")
    # arm A
    pg.click("#again")
    assert pg.locator("input[name=arm][value=A]").is_checked()
    pg.click("#start")
    pg.wait_for_selector("#done"); pg.wait_for_timeout(1500)
    pg.screenshot(path=f"{OUT}/v2_desktop_x3_armA.png")
    pg.click("#done")
    pg.fill("#r_shop", "Сайт магазина"); pg.fill("#r_price", "8990"); pg.fill("#r_del", "0")
    pg.fill("#r_sites", "4"); pg.fill("#r_act", "15")
    for k in ("quality", "csat", "reuse"):
        pg.click(f".rate[data-key={k}] button[data-v='3']")
    pg.click("#save"); pg.wait_for_selector("#again")
    pg.goto(BASE + "/lab", wait_until="networkidle")
    pg.wait_for_selector("#kpis .kpi")
    pg.screenshot(path=f"{OUT}/v2_desktop_l1_lab.png", full_page=True)
    print("lab kpis:", pg.locator("#kpis .kpi").count())
    b.close()
print("errors:", errors or "none")
