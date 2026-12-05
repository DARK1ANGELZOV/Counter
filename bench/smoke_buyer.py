"""Browser smoke test of the buyer flow on the live site (simulator shops)."""
import sys

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:18990"
OUT = "/opt/prilavok/docs/screens"
errors: list[str] = []

with sync_playwright() as p:
    b = p.chromium.launch()
    for label, vp in (("desktop", {"width": 1440, "height": 900}), ("mobile", {"width": 390, "height": 844})):
        ctx = b.new_context(viewport=vp, device_scale_factor=1 if label == "desktop" else 2)
        pg = ctx.new_page()
        pg.on("console", lambda m: errors.append(f"{label} console {m.type}: {m.text}") if m.type == "error" else None)
        pg.on("pageerror", lambda e: errors.append(f"{label} pageerror: {e}"))
        pg.goto(BASE + "/", wait_until="networkidle")
        pg.screenshot(path=f"{OUT}/v2_{label}_1_home.png", full_page=False)
        pg.fill("#msg", "перфоратор до 10 000")
        pg.press("#msg", "Enter")
        pg.wait_for_selector(".results .oc", timeout=15000)
        n = pg.locator(".results .oc").count()
        print(label, "cards:", n)
        pg.screenshot(path=f"{OUT}/v2_{label}_2_results.png", full_page=False)
        # compare first two
        boxes = pg.locator(".results .oc [data-cmp]")
        boxes.nth(0).check()
        boxes.nth(1).check()
        pg.click("#cmpOpen")
        pg.wait_for_selector("#compareBody table", timeout=10000); pg.wait_for_timeout(500)
        pg.screenshot(path=f"{OUT}/v2_{label}_3_compare.png")
        pg.click("#compareBody [data-cadd] >> nth=0")
        pg.wait_for_timeout(600)
        # product sheet
        pg.locator(".results .oc:has([data-act=add]) [data-act=view]").nth(0).click()
        pg.wait_for_selector("#actual:not(:text('проверяю'))", timeout=10000); pg.wait_for_timeout(300)
        pg.screenshot(path=f"{OUT}/v2_{label}_4_product.png")
        pg.click("#productSheet [data-close]"); pg.wait_for_timeout(400)
        # cart
        if label == "mobile":
            pg.click("#fab"); pg.wait_for_timeout(500)
            root = "#cartSheetBody"
        else:
            root = "#cartCol"
        pg.wait_for_selector(f"{root} [data-checkout]:not([disabled])", timeout=10000)
        pg.screenshot(path=f"{OUT}/v2_{label}_5_cart.png")
        pg.click(f"{root} [data-checkout]")
        pg.wait_for_selector(f"{root} [data-pay]", timeout=10000)
        pg.screenshot(path=f"{OUT}/v2_{label}_6_checkout.png")
        with ctx.expect_page() as newp:
            pg.click(f"{root} [data-pay]")
        pay = newp.value
        pay.wait_for_load_state()
        print(label, "payment page:", pay.url.split("?")[0])
        pay.screenshot(path=f"{OUT}/v2_{label}_7_paypage.png")
        btn = pay.locator("button[value=success]").first
        btn.click()
        pay.wait_for_timeout(800)
        pay.close()
        pg.wait_for_selector(f"{root} .callout.ok", timeout=15000)
        pg.screenshot(path=f"{OUT}/v2_{label}_8_paid.png")
        pg.click(f"{root} [data-cs='5']")
        print(label, "paid OK")
        ctx.close()
    b.close()

print("errors:", errors or "none")
