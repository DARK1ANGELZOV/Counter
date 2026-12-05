"""Live check: the buyer page talks to the local-model agent; results render; screenshot."""
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:18990"
OUT = "/opt/prilavok/docs/screens"
errors: list[str] = []
with sync_playwright() as p:
    b = p.chromium.launch()
    for label, vp in (("mobile", {"width": 390, "height": 844}), ("desktop", {"width": 1440, "height": 900})):
        pg = b.new_page(viewport=vp)
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(BASE + "/", wait_until="networkidle")
        print(label, "badge:", pg.inner_text("#modeBadge").replace("\n", " "), "| eyebrow:", pg.inner_text("#eyebrow"))
        pg.fill("#msg", "Где дешевле перфоратор Вихрь П-800?")
        pg.press("#msg", "Enter")
        pg.wait_for_timeout(4000)
        print(label, "wait hint:", pg.inner_text("#convo .m.a:last-of-type")[:120].replace("\n", " "))
        pg.wait_for_selector("#convo .who", timeout=180000)
        pg.wait_for_function("!document.querySelector('#convo .dots')", timeout=180000)
        pg.wait_for_timeout(800)
        replies = [t.inner_text() for t in pg.locator("#convo .m.a").all()]
        print(label, "reply:", replies[-1][:300].replace("\n", " ") if replies else None)
        print(label, "result cards:", pg.locator(".results .oc").count(), "| tool lines:", pg.locator(".tech").count())
        pg.screenshot(path=f"{OUT}/v3_{label}_agent.png", full_page=False)
        pg.close()
    b.close()
print("errors:", errors or "none")
