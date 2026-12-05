"""Record the LIVE product for the demo video: Chrome screencast frames (sharp JPEG + timestamps), a visible cursor,
human-speed typing. Each clip → clips/<name>/NNNNN.jpg + times.json. Payment is on the real YooKassa TEST page.
Usage: python capture.py [clip ...]   (clips: ask, pay, watch, cabinet, verify)
"""
from __future__ import annotations

import base64
import json
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, "/opt/prilavok")
from bench.yk_pay import CARDS  # noqa: E402

BASE = "https://counter.techgems.ru"
OUT = Path("/opt/prilavok-video/clips")
VP = {"width": 1280, "height": 800}
DSF = 1.5

CURSOR = """
(() => {
  if (window.__cur) return; window.__cur = 1;
  const add = () => {
    const c = document.createElement('div'); c.id = '__cursor';
    c.innerHTML = '<svg width="26" height="26" viewBox="0 0 24 24"><path d="M4 2.5 19 13l-6.6 1.2L16 21.5l-3 1.3-3.6-7.3L4 20z" fill="#0A2540" stroke="#fff" stroke-width="1.6" stroke-linejoin="round"/></svg>';
    Object.assign(c.style, {position:'fixed', left:'-40px', top:'-40px', zIndex: 2147483647, pointerEvents:'none', transition:'transform .08s'});
    document.documentElement.appendChild(c);
    addEventListener('mousemove', (e) => { c.style.left = e.clientX - 3 + 'px'; c.style.top = e.clientY - 2 + 'px'; }, true);
    addEventListener('mousedown', (e) => {
      c.style.transform = 'scale(.85)';
      const r = document.createElement('div');
      Object.assign(r.style, {position:'fixed', left: e.clientX - 18 + 'px', top: e.clientY - 18 + 'px', width:'36px', height:'36px',
        borderRadius:'50%', background:'rgba(255,197,49,.55)', zIndex: 2147483646, pointerEvents:'none', transition:'transform .45s ease-out, opacity .45s'});
      document.documentElement.appendChild(r);
      requestAnimationFrame(() => { r.style.transform = 'scale(2.2)'; r.style.opacity = '0'; });
      setTimeout(() => r.remove(), 600);
    }, true);
    addEventListener('mouseup', () => { c.style.transform = ''; }, true);
  };
  if (document.documentElement) add(); else addEventListener('DOMContentLoaded', add);
})();
"""


class Rec:
    """Screencast of one page into clips/<name>/."""
    def __init__(self, ctx, page, name):
        self.dir = OUT / name
        self.dir.mkdir(parents=True, exist_ok=True)
        for f in self.dir.glob("*.jpg"):
            f.unlink()
        self.page, self.times, self.n = page, [], 0
        self.cdp = ctx.new_cdp_session(page)
        self.cdp.on("Page.screencastFrame", self._frame)
        self.cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 92,
                                               "maxWidth": int(VP["width"] * DSF), "maxHeight": int(VP["height"] * DSF)})

    def _frame(self, ev):
        self.n += 1
        (self.dir / f"{self.n:05d}.jpg").write_bytes(base64.b64decode(ev["data"]))
        self.times.append(ev["metadata"]["timestamp"])
        try:
            self.cdp.send("Page.screencastFrameAck", {"sessionId": ev["sessionId"]})
        except Exception:
            pass

    def mark(self, label):
        """A named moment in the clip (for the editor)."""
        self.marks.append([label, time.time()]) if hasattr(self, "marks") else setattr(self, "marks", [[label, time.time()]])

    def stop(self):
        try:
            self.cdp.send("Page.stopScreencast")
        except Exception:
            pass
        (self.dir / "times.json").write_text(json.dumps({"t": self.times, "marks": getattr(self, "marks", []), "end": time.time()}))
        print(self.dir.name, self.n, "frames", round(self.times[-1] - self.times[0], 1) if self.times else 0, "s", flush=True)


def wait(pg, ms):
    pg.wait_for_timeout(ms)


def move_click(pg, loc, pause=250):
    loc.scroll_into_view_if_needed()
    b = loc.bounding_box()
    pg.mouse.move(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2, steps=22)
    wait(pg, pause)
    pg.mouse.down(); wait(pg, 70); pg.mouse.up()


def hover(pg, loc, steps=22):
    b = loc.bounding_box()
    pg.mouse.move(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2, steps=steps)


def type_into(pg, sel, text, delay=55):
    move_click(pg, pg.locator(sel))
    pg.locator(sel).press_sequentially(text, delay=delay)


def smooth_scroll(pg, dy, steps=30, ms=16, sel=None):
    for _ in range(steps):
        if sel:
            pg.evaluate(f"document.querySelector({json.dumps(sel)}).scrollBy(0, {dy / steps})")
        else:
            pg.mouse.wheel(0, dy / steps)
        wait(pg, ms)


def new_ctx(b, mode="fast"):
    ctx = b.new_context(viewport=VP, device_scale_factor=DSF, locale="ru-RU")
    ctx.add_init_script(CURSOR)
    ctx.add_init_script(f"localStorage.setItem('prilavok_mode', '{mode}');")
    return ctx


def clip_ask(b):
    """Home → the dacha set in AI mode → Енот thinks → plan across shops."""
    ctx = new_ctx(b, "ai")
    pg = ctx.new_page()
    pg.goto(BASE + "/", wait_until="networkidle")
    pg.mouse.move(900, 600)
    r = Rec(ctx, pg, "ask")
    wait(pg, 1500)
    type_into(pg, "#msg", "Собери для дачи: триммер, шланг и колонку до 15 000 ₽", delay=60)
    wait(pg, 400)
    r.mark("send")
    pg.keyboard.press("Enter")
    pg.wait_for_selector(".plan [data-plan-add=best]", timeout=120000)
    r.mark("answer")
    wait(pg, 1200)
    pg.mouse.move(640, 500, steps=10)
    smooth_scroll(pg, 520, steps=45)
    wait(pg, 1500)
    hover(pg, pg.locator(".plan [data-plan-add=best]"))
    wait(pg, 600)
    r.mark("add")
    move_click(pg, pg.locator(".plan [data-plan-add=best]"))
    wait(pg, 2500)
    r.stop()
    ctx.close()


def clip_pay(b):
    """Fast search → product card (live check, −10%) → cart → fixed sum → REAL YooKassa test page → paid."""
    ctx = new_ctx(b, "fast")
    pg = ctx.new_page()
    pg.goto(BASE + "/", wait_until="networkidle")
    pg.mouse.move(900, 600)
    r = Rec(ctx, pg, "pay")
    wait(pg, 800)
    type_into(pg, "#msg", "перфоратор Зубр", delay=60)
    pg.keyboard.press("Enter")
    pg.wait_for_selector(".results:last-of-type .oc", timeout=30000)
    wait(pg, 1200)
    names = pg.locator(".results:last-of-type .oc .nm").all_inner_texts()
    shops = pg.locator(".results:last-of-type .oc .shop").all_inner_texts()
    i = next(k for k, (n, s) in enumerate(zip(names, shops)) if "Зубр ЗП-26" in n and "ИнструментПро" in s)
    card = pg.locator(".results:last-of-type .oc").nth(i)
    r.mark("card")
    move_click(pg, card.locator("[data-act=view]"))
    pg.wait_for_function("document.querySelector('#actual') && !document.querySelector('#actual').textContent.includes('проверяю')")
    wait(pg, 1800)
    move_click(pg, pg.locator("#pAdd"))
    pg.wait_for_selector("#cartCol [data-checkout]:not([disabled])")
    wait(pg, 600)
    box = pg.locator("#cartCol [data-contact]")
    if box.count():
        move_click(pg, box.first)
        box.first.press_sequentially("buyer@example.com", delay=40)
    wait(pg, 500)
    r.mark("checkout")
    move_click(pg, pg.locator("#cartCol [data-checkout]"))
    pg.wait_for_selector("#cartCol [data-pay]")
    wait(pg, 600)
    hover(pg, pg.locator("#cartCol .mandate"))
    wait(pg, 2200)
    r.mark("pay")
    with ctx.expect_page() as pp:
        move_click(pg, pg.locator("#cartCol [data-pay]"))
    yk = pp.value
    r.stop()
    # the payment page: its own recording
    yk.wait_for_load_state("domcontentloaded")
    ry = Rec(ctx, yk, "yookassa")
    yk.wait_for_load_state("networkidle", timeout=60000)
    yk.mouse.move(700, 500)
    if yk.locator("input[name=card-number]").count() == 0:
        move_click(yk, yk.get_by_text(re.compile(r"^(Банковская карта|Bank card)$")).first)
    yk.wait_for_selector("input[name=card-number]", timeout=30000)
    wait(yk, 600)
    type_into(yk, "input[name=card-number]", CARDS["success"], delay=45)
    type_into(yk, "input[name=expiry-month]", "12", delay=80)
    type_into(yk, "input[name=expiry-year]", "30", delay=80)
    type_into(yk, "input[name=security-code]", "123", delay=80)
    wait(yk, 500)
    move_click(yk, yk.locator("button").filter(has_text=re.compile(r"Заплатить|Pay")).first)
    for _ in range(60):
        wait(yk, 1000)
        if "/success" in yk.url:
            break
    wait(yk, 2500)
    ry.stop()
    yk.close()
    pg.bring_to_front()
    r2 = Rec(ctx, pg, "paid")
    pg.wait_for_selector("#cartCol .callout.ok", timeout=90000)
    wait(pg, 3500)
    r2.stop()
    ctx.close()


def clip_watch(b):
    """Headphones → product → «Купить, когда подешевеет» → limit → my watches."""
    ctx = new_ctx(b, "fast")
    pg = ctx.new_page()
    pg.goto(BASE + "/", wait_until="networkidle")
    pg.mouse.move(900, 600)
    r = Rec(ctx, pg, "watch")
    wait(pg, 600)
    type_into(pg, "#msg", "наушники Звукон Air 3", delay=55)
    pg.keyboard.press("Enter")
    pg.wait_for_selector(".results:last-of-type .oc", timeout=30000)
    wait(pg, 1500)
    names = pg.locator(".results:last-of-type .oc .nm").all_inner_texts()
    shops = pg.locator(".results:last-of-type .oc .shop").all_inner_texts()
    i = next(k for k, (n, s) in enumerate(zip(names, shops)) if "Air 3" in n and "ТехноДом" in s)
    move_click(pg, pg.locator(".results:last-of-type .oc").nth(i).locator("[data-act=view]"))
    pg.wait_for_selector("#pWatch")
    wait(pg, 1500)
    r.mark("watch")
    move_click(pg, pg.locator("#pWatch"))
    pg.wait_for_selector("#wPrice")
    wait(pg, 900)
    move_click(pg, pg.locator("#wPrice"))
    pg.locator("#wPrice").fill("")
    pg.locator("#wPrice").press_sequentially("11500", delay=120)
    wait(pg, 1500)
    save = pg.locator("#wSave")
    move_click(pg, save)
    wait(pg, 2500)
    r.stop()
    ctx.close()


def clip_cabinet(b):
    key = None
    for line in Path("/root/prilavok-shop-keys.txt").read_text().splitlines():
        parts = line.split()
        if parts and parts[0] == "tehnodom-352c":
            key = next(p for p in parts if p.startswith("shop_"))
    ctx = new_ctx(b)
    pg = ctx.new_page()
    pg.goto(BASE + "/shop", wait_until="networkidle")
    pg.mouse.move(900, 600)
    r = Rec(ctx, pg, "cabinet")
    wait(pg, 800)
    move_click(pg, pg.locator("#key"))
    pg.locator("#key").press_sequentially(key, delay=8)  # a password field: shown as dots
    wait(pg, 300)
    move_click(pg, pg.locator("#enter"))
    pg.wait_for_selector("#app:not([hidden]) #demand", timeout=15000)
    wait(pg, 1500)
    pg.mouse.move(640, 450, steps=10)
    smooth_scroll(pg, pg.locator("#demand").bounding_box()["y"] - 180, steps=40)
    wait(pg, 3500)
    r.stop()
    ctx.close()


def clip_verify(b):
    ctx = new_ctx(b)
    pg = ctx.new_page()
    pg.goto(BASE + "/verify", wait_until="networkidle")
    pg.mouse.move(640, 450)
    r = Rec(ctx, pg, "verify")
    wait(pg, 1500)
    smooth_scroll(pg, 900, steps=90, ms=22)
    wait(pg, 1200)
    r.stop()
    ctx.close()


CLIPS = {"ask": clip_ask, "pay": clip_pay, "watch": clip_watch, "cabinet": clip_cabinet, "verify": clip_verify}

if __name__ == "__main__":
    names = sys.argv[1:] or list(CLIPS)
    with sync_playwright() as p:
        b = p.chromium.launch()
        for n in names:
            try:
                CLIPS[n](b)
            except Exception as e:  # keep going: report and re-run that clip alone
                print("FAIL", n, repr(e)[:300], flush=True)
        b.close()
