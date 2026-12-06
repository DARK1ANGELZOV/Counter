"""Record the live flow for the 60-second «how it works» film: a task in plain words → Енот's answer →
cart → fixed sum → REAL YooKassa test page (card 4111…) → paid. Clips → /opt/prilavok-video/algo/clips/<name>/."""
from __future__ import annotations

import re
import sys

sys.path.insert(0, "/opt/prilavok-video")
import capture as C  # noqa: E402
from pathlib import Path  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

C.OUT = Path("/opt/prilavok-video/algo/clips")
TASK = "Надо просверлить бетонную стену под полку, перфоратор есть. До 1000 ₽"


def flow(b):
    ctx = C.new_ctx(b, "ai")
    pg = ctx.new_page()
    pg.goto(C.BASE + "/", wait_until="networkidle")
    pg.mouse.move(900, 600)
    r = C.Rec(ctx, pg, "ask")
    C.wait(pg, 1200)
    C.type_into(pg, "#msg", TASK, delay=48)
    C.wait(pg, 350)
    r.mark("send")
    pg.keyboard.press("Enter")
    pg.wait_for_selector(".results:last-of-type .oc [data-act=add]", timeout=180000)
    r.mark("answer")
    C.wait(pg, 2500)
    card = pg.locator(".results:last-of-type .oc").filter(has_text="Набор буров").first
    C.hover(pg, card)
    C.wait(pg, 500)
    r.mark("add")
    C.move_click(pg, card.locator("[data-act=add]"))
    pg.wait_for_selector("#cartCol [data-checkout]:not([disabled])", timeout=30000)
    C.wait(pg, 700)
    box = pg.locator("#cartCol [data-contact]")
    if box.count():
        C.move_click(pg, box.first)
        box.first.press_sequentially("buyer@example.com", delay=35)
    C.wait(pg, 400)
    r.mark("checkout")
    C.move_click(pg, pg.locator("#cartCol [data-checkout]"))
    pg.wait_for_selector("#cartCol [data-pay]", timeout=30000)
    C.wait(pg, 500)
    C.hover(pg, pg.locator("#cartCol .mandate"))
    C.wait(pg, 2000)
    r.mark("pay")
    with ctx.expect_page() as pp:
        C.move_click(pg, pg.locator("#cartCol [data-pay]"))
    yk = pp.value
    r.stop()
    yk.wait_for_load_state("domcontentloaded")
    ry = C.Rec(ctx, yk, "yookassa")
    yk.wait_for_load_state("networkidle", timeout=60000)
    yk.mouse.move(700, 500)
    if yk.locator("input[name=card-number]").count() == 0:
        C.move_click(yk, yk.get_by_text(re.compile(r"^(Банковская карта|Bank card)$")).first)
    yk.wait_for_selector("input[name=card-number]", timeout=30000)
    C.wait(yk, 500)
    C.type_into(yk, "input[name=card-number]", C.CARDS["success"], delay=40)
    C.type_into(yk, "input[name=expiry-month]", "12", delay=70)
    C.type_into(yk, "input[name=expiry-year]", "30", delay=70)
    C.type_into(yk, "input[name=security-code]", "123", delay=70)
    C.wait(yk, 400)
    C.move_click(yk, yk.locator("button").filter(has_text=re.compile(r"Заплатить|Pay")).first)
    for _ in range(60):
        C.wait(yk, 1000)
        if "/success" in yk.url:
            break
    C.wait(yk, 2000)
    ry.stop()
    yk.close()
    pg.bring_to_front()
    r2 = C.Rec(ctx, pg, "paid")
    pg.wait_for_selector("#cartCol .callout.ok", timeout=90000)
    C.wait(pg, 3000)
    r2.stop()
    oid = pg.evaluate("(document.body.innerText.match(/PR-[0-9A-F]{8}/)||[''])[0]")
    print("ORDER", oid)
    ctx.close()


if __name__ == "__main__":
    with sync_playwright() as p:
        b = p.chromium.launch()
        flow(b)
        b.close()
