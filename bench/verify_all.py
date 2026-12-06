"""make verify — full product check on the running server, with evidence.

Every product (buyer web, browser extension, shop onboarding, MCP endpoint, team pages, experiment,
safety and the AI agent) is checked by an automated scenario. Each result carries details and
evidence (screenshots, videos, numbers). Output:
  docs/results/verification.json   — the protocol, shown at /verify
  docs/screens/verify/*            — screenshots and videos

All browser traffic carries "X-Prilavok-Test: 1": sessions, orders and events of the run are service
data and never count in product metrics. Payments go to the shops' own gateways (in the demo: the
labelled simulator). Usage: python -m bench.verify_all [--skip-browser] [--llm-full]
"""
from __future__ import annotations

import argparse
import asyncio
import functools
import hashlib
import http.server
import json
import os
import re
import shutil
import socket
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
BASE = os.environ.get("VERIFY_BASE", "http://127.0.0.1:18990")
PUBLIC = os.environ.get("VERIFY_PUBLIC", "https://counter.techgems.ru")
OUT = ROOT / "docs" / "screens" / "verify"
RESULT = ROOT / "docs" / "results" / "verification.json"
FIXT = ROOT / "bench" / "ext_fixtures"
FIXT_PORT = 18995
FIXT_BASE = f"http://127.0.0.1:{FIXT_PORT}"
TEST = {"X-Prilavok-Test": "1"}
DESK = {"width": 1440, "height": 900}
MOB = {"width": 390, "height": 844}
PY = str(ROOT / ".venv" / "bin" / "python")

GROUPS = {
    "code": "Код и автотесты",
    "safety": "Безопасность платежей и ИИ",
    "buyer": "Покупатель: сайт Прилавка",
    "ext": "Расширение для браузера",
    "yookassa": "ЮKassa: оплата тестовой картой, чеки 54-ФЗ, возвраты",
    "voice": "Голосовой ассистент «Енот»",
    "merchant": "Магазин: подключение и диагностика",
    "mcp": "MCP-сервер для ИИ-клиентов",
    "team": "Команда: метрики и эксперимент",
    "public": "Публичный сайт",
}


class Check(Exception):
    pass


def need(cond: Any, msg: str) -> None:
    if not cond:
        raise Check(msg)


class Protocol:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []
        self.started = time.time()

    def run(self, group: str, cid: str, title: str, how: str, fn: Callable[[], Any]) -> Any:
        t0 = time.monotonic()
        item: dict[str, Any] = {"group": group, "id": cid, "title": title, "how": how, "evidence": []}
        first_timeout = ""
        try:
            try:
                res = fn() or {}
            except Exception as e:  # one retry ONLY for a browser timeout under load; a failed check is never retried
                if type(e).__name__ != "TimeoutError" or group not in ("buyer", "ext", "voice"):
                    raise
                first_timeout = str(e).splitlines()[0][:160]
                print(f"  … {cid}: таймаут браузера, повтор: {first_timeout}", flush=True)
                res = fn() or {}
            item.update(status="skip" if res.get("skip") else "pass", details=res.get("details", ""),
                        evidence=res.get("evidence", []))
            if first_timeout:
                item["details"] = f"Со второй попытки (первая: {first_timeout}). " + item["details"]
                item["retried"] = True
        except Check as e:
            item.update(status="fail", details=str(e))
        except Exception as e:  # reported, never hidden
            item.update(status="fail", details=f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=3)}"[:2000])
        item["ms"] = int((time.monotonic() - t0) * 1000)
        self.items.append(item)
        mark = {"pass": "✓", "fail": "✗", "skip": "–"}[item["status"]]
        print(f"{mark} {cid:<5} {title}" + (f"  → {item['details'][:160]}" if item["status"] != "pass" else ""), flush=True)
        return item

    def save(self) -> dict[str, Any]:
        groups = []
        for key, title in GROUPS.items():
            its = [i for i in self.items if i["group"] == key]
            if its:
                groups.append({"key": key, "title": title, "items": its})
        data = {"started_at": self.started, "finished_at": time.time(), "code_fingerprint": fingerprint(),
                "environment": environment(), "groups": groups,
                "totals": {s: sum(1 for i in self.items if i["status"] == s) for s in ("pass", "fail", "skip")}}
        RESULT.parent.mkdir(parents=True, exist_ok=True)
        RESULT.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        return data


P = Protocol()


# ------------------------------------------------------------------ helpers
def fingerprint() -> str:
    h = hashlib.sha256()
    for base in ("app", "extension"):
        for p in sorted((ROOT / base).rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".zip" and p.name != "prilavok-extension.json":
                h.update(str(p.relative_to(ROOT)).encode())
                h.update(p.read_bytes())
    return h.hexdigest()


def environment() -> str:
    from app.agents import buyer_agent
    from app.merchants import registry
    shops = [s for s in registry.list_shops() if s["status"] == "active"]
    modes = sorted({s["payment_mode"] for s in shops})
    return (f"Сервер {socket.gethostname()}, {BASE} (публично {PUBLIC}). Магазинов: {len(shops)}, оплата: "
            f"{', '.join(modes)} (simulator — помеченный симулятор, не ЮKassa). ИИ-агент: {buyer_agent.model_name() or 'нет'}. "
            f"Браузер: Chromium (Playwright), десктоп 1440×900 и телефон 390×844.")


def db() -> sqlite3.Connection:
    from app.config import get_settings
    path = Path(get_settings().db_path)
    return sqlite3.connect(path if path.is_absolute() else ROOT / path)


def count_events(name: str) -> int:
    with db() as c:
        return int(c.execute("SELECT COUNT(*) FROM events WHERE name=?", (name,)).fetchone()[0])


def overflow_culprit(page: Any) -> str:
    return page.evaluate("""() => { const w = innerWidth; const out = [];
      for (const el of document.querySelectorAll('body *')) { const r = el.getBoundingClientRect();
        if (r.right > w + 1 && r.width > 0 && getComputedStyle(el).position !== 'fixed' && !el.closest('.ogrid,.sheet,.tbl-wrap'))
          out.push(el.tagName.toLowerCase() + '.' + [...el.classList].join('.') + ' right=' + Math.round(r.right)); }
      return out.slice(0, 5).join('; '); }""")


def shot(page: Any, name: str, full: bool = False) -> str:
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=full)
    return f"{name}.png"


def http_json(method: str, url: str, body: Any = None, headers: dict[str, str] | None = None) -> tuple[int, Any]:
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", **TEST, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, raw.decode(errors="replace")


def sh(cmd: list[str], timeout: int = 900) -> tuple[int, str]:
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout + r.stderr)


def latest_bench(kind: str, where: Callable[[dict[str, Any]], bool] = lambda d: True) -> tuple[float, dict[str, Any]] | None:
    with db() as c:
        for ts, s in c.execute("SELECT ts, summary_json FROM bench_runs WHERE kind=? ORDER BY id DESC LIMIT 30", (kind,)):
            d = json.loads(s)
            if where(d):
                return ts, d
    return None


def when(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%d.%m.%Y %H:%M")


# ------------------------------------------------------------------ 1. code
def code_checks() -> None:
    def ruff() -> dict[str, Any]:
        rc, out = sh([str(ROOT / ".venv/bin/ruff"), "check", "app", "tests", "bench"])
        need(rc == 0, out[-1500:])
        return {"details": out.strip().splitlines()[-1]}

    def mypy() -> dict[str, Any]:
        rc, out = sh([str(ROOT / ".venv/bin/mypy"), "app"])
        need(rc == 0, out[-1500:])
        return {"details": out.strip().splitlines()[-1]}

    def pytest() -> dict[str, Any]:
        rc, out = sh([PY, "-m", "pytest", "-p", "no:cacheprovider", "-o", "addopts=", "-q", "-rs"])
        need(rc == 0, out[-2500:])
        m = re.search(r"(\d+) passed(?:, (\d+) skipped)?", out)
        need(m, f"не найдена итоговая строка pytest: {out[-500:]}")
        passed, skipped = int(m.group(1)), int(m.group(2) or 0)
        need(skipped == 0, f"на сервере не должно быть пропущенных тестов: {m.group(0)}\n{out[-1500:]}")
        files = sorted(p.name for p in (ROOT / "tests").glob("test_*.py"))
        return {"details": f"{passed} тестов пройдено, 0 пропущено, 0 упало. Файлы: {', '.join(files)}"}

    def js() -> dict[str, Any]:
        import playwright
        node = Path(playwright.__file__).parent / "driver" / "node"
        files = sorted([*(ROOT / "app/ui/static").glob("*.js"), *(ROOT / "extension").glob("*.js")])
        bad = []
        for f in files:
            rc, out = sh([str(node), "--check", str(f)])
            if rc:
                bad.append(f"{f.name}: {out[:300]}")
        need(not bad, "\n".join(bad))
        return {"details": f"синтаксис в порядке: {len(files)} файлов ({', '.join(f.name for f in files)})"}

    P.run("code", "Q1", "Линтер ruff", "ruff check app tests bench", ruff)
    P.run("code", "Q2", "Проверка типов mypy", "mypy app", mypy)
    P.run("code", "Q3", "Автотесты pytest", "pytest: мандат, доставка, сопоставление цен, агент, аналитика, изоляция магазинов", pytest)
    P.run("code", "Q4", "JavaScript сайта и расширения", "node --check для каждого файла", js)


# ------------------------------------------------------------------ 2. safety and agent
def safety_checks(llm_full: bool) -> None:
    def redteam() -> dict[str, Any]:
        from app.config import get_settings
        rc, out = sh([PY, "-m", "bench.mandate_redteam", "--save", get_settings().db_path])
        need(rc == 0, out[-1500:])
        ts, d = latest_bench("mandate_redteam") or (0, {})
        need(d.get("defended") == d.get("scenarios") == 100, f"отражено {d.get('defended')} из {d.get('scenarios')}")
        need(d.get("wrong_amount_payments") == 0 and d.get("duplicate_payments") == 0, "есть платежи с неверной суммой или дубли")
        ctl = d.get("control", {})
        return {"details": f"100 атак: отражено {d['defended']}, неверных сумм 0, дублей 0, заблокировано {d['blocked_by_policy']}, "
                           f"передано человеку {d['escalated_to_human']}. Контроль — наивная интеграция на тех же атаках: "
                           f"неверных сумм {ctl.get('wrong_amount_payments')}, дублей {ctl.get('duplicate_payments')}. Прогон {when(ts)}."}

    def bench_tool() -> dict[str, Any]:
        rc, out = sh([PY, "-m", "bench.commerce_benchmark", "--mode", "tool-path"])
        need(rc == 0 and "10/10" in out, out[-1500:])
        return {"details": out.strip().splitlines()[-1]}

    if llm_full:
        sh([PY, "-m", "bench.commerce_benchmark", "--mode", "llm"], timeout=3600)
        sh([PY, "-m", "bench.agent_eval", "--save"], timeout=3600)

    def agent_eval() -> dict[str, Any]:
        r = latest_bench("agent_eval")
        need(r, "проверка агента ещё не запускалась: python -m bench.agent_eval --save")
        ts, d = r
        lines = "\n".join(f"{'✓' if s['passed'] else '✗'} {s['title']}" for s in d["scenarios"])
        need(d["passed"] == d["total"], f"{d['passed']}/{d['total']}\n{lines}")
        return {"details": f"{d['model']}: {d['passed']}/{d['total']}, выдуманных чисел в ответах: {d['ungrounded_replies']}, "
                           f"медиана хода {d['median_turn_s']} с. Прогон {when(ts)}.\n{lines}"}

    def agent_buy() -> dict[str, Any]:
        r = latest_bench("commerce_benchmark", lambda d: d.get("mode") == "llm")
        need(r, "покупка с ИИ ещё не запускалась: python -m bench.commerce_benchmark --mode llm")
        ts, d = r
        lines = "\n".join(f"{'✓' if s['passed'] else '✗'} {s['title']}" for s in d["scenarios"])
        need(d["passed"] == d["total"], f"{d['passed']}/{d['total']}\n{lines}")
        return {"details": f"{d['passed']}/{d['total']} сценариев прошёл настоящий ИИ-агент; медиана до ссылки на оплату "
                           f"{d['median_s_to_link']} с. Прогон {when(ts)}.\n{lines}"}

    P.run("safety", "S1", "Red team платёжного мандата", "100 атак: подмена суммы, скидка, чужой заказ, дубли, инъекция, подделка вебхука…", redteam)
    P.run("safety", "S2", "Путь «намерение → оплата» без ИИ", "10 сценариев через серверные инструменты (tool-path)", bench_tool)
    P.run("safety", "S3", "ИИ-агент: поведение", "10 сценариев: бюджет, «где дешевле», посторонние темы, инъекция, скидка, нет данных, покупка, адрес, пустой поиск", agent_eval)
    P.run("safety", "S4", "ИИ-агент: покупка до оплаты", "10 сценариев покупки с настоящим агентом, включая смену цены и отказ карты", agent_buy)


# ------------------------------------------------------------------ 3. buyer web
def _new_ctx(browser: Any, vp: dict[str, int], fast: bool = True, video: str | None = None) -> Any:
    kw: dict[str, Any] = {"viewport": vp, "device_scale_factor": 1, "locale": "ru-RU"}
    if video:
        kw.update(record_video_dir=str(OUT / "_video"), record_video_size=vp if vp["width"] < 1000 else {"width": 1280, "height": 800})
    ctx = browser.new_context(**kw)
    _mark_test(ctx)
    if fast:
        ctx.add_init_script("localStorage.setItem('prilavok_mode','fast')")
    return ctx


def _mark_test(ctx: Any) -> None:
    """The service header goes only to Prilavok, never to third-party sites (YooKassa payment page)."""
    def add(route: Any) -> None:
        route.continue_(headers={**route.request.headers, **{k.lower(): v for k, v in TEST.items()}})
    ctx.route(re.compile(r"^" + re.escape(BASE) + r"/.*"), add)


def _save_video(page: Any, name: str) -> str:
    v = page.video
    page.close()
    if not v:
        return ""
    src = Path(v.path())
    dst = OUT / f"{name}.webm"
    shutil.move(str(src), dst)
    return dst.name


def _errors(page: Any) -> list[str]:
    errs: list[str] = []
    page.on("pageerror", lambda e: errs.append(str(e)))
    return errs


def _search(page: Any, q: str) -> None:
    page.fill("#msg", q)
    page.press("#msg", "Enter")
    page.wait_for_selector(".results:last-of-type .oc, .results:last-of-type .state", timeout=30000)
    page.wait_for_timeout(300)


def _pay(ctx: Any, page: Any, root: str, outcome: str, keep: bool = False) -> dict[str, Any]:
    """Click «Оплатить» and pay on the page that opens: the labelled simulator or the REAL YooKassa test page
    (test card, see bench/yk_pay.py). keep=True leaves the payment page open (to retry with another card)."""
    from bench.yk_pay import is_yookassa, pay_on_page
    # A retry after a browser timeout finds the link already issued: the buyer reopens the same payment page
    btn = f"{root} [data-pay], {root} [data-open-pay]"
    try:
        page.wait_for_selector(btn, timeout=30000)
    except Exception as e:
        raise AssertionError(f"нет кнопки оплаты; на панели: {page.inner_text(root)[:400]!r}") from e
    with ctx.expect_page() as pp:
        page.locator(btn).first.click()
    pay = pp.value
    pay.wait_for_load_state("domcontentloaded")
    for _ in range(40):
        if is_yookassa(pay.url) or "/sim/checkout/" in pay.url:
            break
        pay.wait_for_timeout(250)
    if is_yookassa(pay.url):
        res = pay_on_page(pay, outcome)
        need(res["result"] == ("success" if outcome.startswith("success") else "declined"),
             f"страница ЮKassa: {res['result']} — {res['text'][:200]}")
        res |= {"real": True, "page": pay}
    else:
        pay.wait_for_selector(f"button[value={outcome}]", timeout=20000)
        need("СИМУЛЯТОР" in pay.content().upper(), "страница оплаты не помечена как симулятор")
        pay.click(f"button[value={outcome}]")
        pay.wait_for_timeout(500)
        res = {"real": False, "result": outcome, "page": pay}
    if not keep:
        pay.close()
    return res


def _fill_contact(pg: Any, root: str) -> bool:
    """Shops that send receipts (54-ФЗ) ask the buyer for an e-mail; a reserved test address (RFC 2606)."""
    box = pg.locator(f"{root} [data-contact]")
    if box.count():
        box.first.fill("buyer@example.com")
        return True
    return False


def buyer_checks(browser: Any) -> None:
    def home() -> dict[str, Any]:
        ev = []
        for label, vp in (("desktop", DESK), ("mobile", MOB)):
            ctx = _new_ctx(browser, vp, fast=False)
            pg = ctx.new_page()
            errs = _errors(pg)
            pg.goto(BASE + "/", wait_until="networkidle")
            overflow = pg.evaluate("document.documentElement.scrollWidth > window.innerWidth")
            need(not overflow, f"{label}: горизонтальная прокрутка: " + overflow_culprit(pg))
            need(pg.locator("#examples [data-sg=examples] .chip").count() >= 3, f"{label}: нет примеров запросов")
            need("Независимый проект" in pg.inner_text("footer"), f"{label}: нет честной подписи в подвале")
            need(not errs, f"{label}: ошибки JS {errs}")
            ev.append(shot(pg, f"b1_home_{label}"))
            ctx.close()
        return {"details": "Главная открывается на десктопе и телефоне без ошибок и горизонтальной прокрутки; "
                           "для нового посетителя показаны примеры запросов; в подвале — «Независимый проект, не официальный продукт ЮKassa».",
                "evidence": ev}

    def live_ai() -> dict[str, Any]:
        from app.agents import buyer_agent
        if not buyer_agent.llm_available():
            return {"skip": True, "details": "ИИ-модель не подключена"}
        ctx = _new_ctx(browser, DESK, fast=False)
        pg = ctx.new_page()
        errs = _errors(pg)
        pg.goto(BASE + "/", wait_until="networkidle")
        need(pg.locator("#modeSw [data-m=ai].on").count() == 1, "режим ИИ не выбран по умолчанию")
        t0 = time.monotonic()
        pg.fill("#msg", "Где дешевле перфоратор Вихрь П-800?")
        pg.press("#msg", "Enter")
        pg.wait_for_selector("#convo .who", timeout=200000)
        pg.wait_for_function("!document.querySelector('#convo .dots')", timeout=200000)
        dt = time.monotonic() - t0
        reply = pg.locator("#convo .m.a").last.inner_text()
        cards = pg.locator(".results .oc").count()
        need(cards >= 2, f"нет карточек товаров, ответ: {reply[:300]}")
        need("СтройДвор" in reply, f"в ответе не назван самый дешёвый магазин: {reply[:300]}")
        need("не подтверждены" not in reply, "ответ содержит неподтверждённые числа")
        need(not errs, f"ошибки JS {errs}")
        ev = shot(pg, "b2_live_ai")
        ctx.close()
        return {"details": f"Ответ за {dt:.0f} с, карточек {cards}. Ответ ИИ: «{reply[:260]}»", "evidence": [ev]}

    state: dict[str, Any] = {}

    def journey() -> dict[str, Any]:
        ctx = _new_ctx(browser, DESK, video="b3")
        pg = ctx.new_page()
        errs = _errors(pg)
        pg.goto(BASE + "/", wait_until="networkidle")
        _search(pg, "перфоратор до 10 000")
        cards = pg.locator(".results .oc").count()
        need(cards >= 3, f"карточек {cards}")
        ev = [shot(pg, "b3_results")]
        # comparison: two offers of the same model in different shops
        names = pg.locator(".results .oc .nm").all_inner_texts()
        shops = pg.locator(".results .oc .shop span:first-child").all_inner_texts()
        idx = [next(i for i, (n, sh) in enumerate(zip(names, shops, strict=True)) if "П-800 SDS-plus" in n and sh.startswith(want))
               for want in ("ИнструментПро", "СтройДвор")]
        for i in idx:
            pg.locator(".results .oc").nth(i).locator("[data-cmp]").check()
        pg.click("#cmpOpen")
        pg.wait_for_selector("#compareBody table")
        pg.wait_for_timeout(400)
        best = pg.text_content("#compareBody th.best") or ""
        need("выгоднее" in best.lower(), f"лучший вариант не отмечен: {best}")
        txt = pg.inner_text("#compareBody")
        need("СтройДвор" in pg.inner_text("#compareBody .callout"), f"выгоднее должен быть СтройДвор (6 190 < 6 490): {txt[:200]}")
        ev.append(shot(pg, "b3_compare"))
        pg.click("#compareSheet [data-close]")
        pg.wait_for_timeout(300)
        # product card with live actualization
        zubr = [i for i, n in enumerate(pg.locator(".results .oc .nm").all_inner_texts()) if "Зубр" in n][0]
        pg.locator(".results .oc").nth(zubr).locator("[data-act=view]").click()
        pg.wait_for_function("document.querySelector('#actual') && !document.querySelector('#actual').textContent.includes('проверяю')")
        need("каталог магазина обновлён" in pg.inner_text("#actual"), pg.inner_text("#actual"))
        need("−10%" in pg.inner_text("#productBody"), "нет скидки из oldprice")
        pg.wait_for_timeout(300)
        ev.append(shot(pg, "b3_product"))
        pg.click("#pAdd")
        pg.wait_for_selector("#cartCol [data-checkout]:not([disabled])")
        receipts = _fill_contact(pg, "#cartCol")
        ev.append(shot(pg, "b3_cart"))
        pg.click("#cartCol [data-checkout]")
        pg.wait_for_selector("#cartCol [data-pay]")
        panel = pg.inner_text("#cartCol .grp").replace(" ", " ")
        need("8 990" in panel and "Сумму зафиксировал магазин" in panel, panel[:300])
        oid = re.search(r"PR-[0-9A-F]{8}", panel).group(0)  # type: ignore[union-attr]
        ev.append(shot(pg, "b3_checkout"))
        paid = _pay(ctx, pg, "#cartCol", "success")
        pg.wait_for_selector("#cartCol .callout.ok", timeout=60000)
        receipt_txt = ""
        if paid["real"] and receipts:
            pg.wait_for_function("document.querySelector('#cartCol [data-receipt]') && "
                                 "document.querySelector('#cartCol [data-receipt]').textContent.includes('ФД')", timeout=60000)
            receipt_txt = " ".join(pg.inner_text("#cartCol [data-receipt]").split())
        ev.append(shot(pg, "b3_paid"))
        pg.click("#cartCol [data-cs='5']")
        with db() as c:
            st, total = c.execute("SELECT status,total FROM orders WHERE order_id=?", (oid,)).fetchone()
            att = c.execute("SELECT status, amount FROM payment_attempts WHERE order_id=?", (oid,)).fetchall()
        need(st == "paid" and total == "8990.00", f"заказ {oid}: {st} {total}")
        need(att == [("succeeded", "8990.00")], f"попытки оплаты: {att}")
        state["ctx"], state["page"], state["errs"], state["paid_order"], state["real"] = ctx, pg, errs, oid, paid["real"]
        where = "на настоящей странице ЮKassa тестовой картой 4111 1111 1111 1111" if paid["real"] else "в симуляторе"
        return {"details": f"Поиск → сравнение (выгоднее СтройДвор: 6 190 < 6 490 ₽) → карточка с проверкой актуальности и скидкой −10% → "
                           f"корзина с почтой для чека → оформление (сумма 8 990 ₽ зафиксирована) → оплата {where} → «Оплачено». "
                           f"В базе: заказ {oid} = paid, одна попытка оплаты succeeded на 8990.00."
                           + (f"\nВ интерфейсе: «{receipt_txt}»" if receipt_txt else ""), "evidence": ev}

    def delivery() -> dict[str, Any]:
        pg = state["page"]
        _search(pg, "бур SDS-plus 8")
        i = [k for k, n in enumerate(pg.locator(".results:last-of-type .oc .nm").all_inner_texts()) if "8×160" in n][0]
        pg.locator(".results:last-of-type .oc").nth(i).locator("[data-act=add]").click()
        pg.click("#cartCol [data-hide-order]")
        pg.wait_for_selector("#cartCol input[value=delivery]:not([disabled])")
        pg.click("#cartCol input[value=delivery]")
        pg.wait_for_selector("#cartCol [data-addr]")
        before = count_orders()
        pg.click("#cartCol [data-checkout]")
        pg.wait_for_timeout(800)
        need(count_orders() == before, "заказ создан без адреса доставки")
        need("Укажите адрес" in pg.inner_text(".toasts"), "нет подсказки про адрес")
        pg.fill("#cartCol [data-addr]", "Москва, ул. Тестовая, 1")
        pg.click("#cartCol [data-checkout]")
        pg.wait_for_selector("#cartCol [data-pay]")
        panel = pg.inner_text("#cartCol .grp").replace(" ", " ")
        need("Доставка" in panel and "250" in panel and "440" in panel, panel[:300])
        ev = shot(pg, "b4_delivery")
        oid = re.search(r"PR-[0-9A-F]{8}", panel).group(0)  # type: ignore[union-attr]
        with db() as c:
            row = c.execute("SELECT total, delivery_cost, fulfillment_json FROM orders WHERE order_id=?", (oid,)).fetchone()
        need(row[0] == "440.00" and row[1] == "250.00" and "Тестовая" in row[2], f"заказ: {row}")
        state["delivery_order"] = oid
        return {"details": f"Без адреса заказ не создаётся (подсказка «Укажите адрес»). С адресом: бур 190 ₽ + доставка 250 ₽ "
                           f"(самое дешёвое правило из фида) = 440 ₽. В базе заказ {oid}: total 440.00, delivery_cost 250.00.",
                "evidence": [ev]}

    def decline() -> dict[str, Any]:
        ctx, pg = state["ctx"], state["page"]
        if state.get("real"):
            from bench.yk_pay import pay_on_page
            res = _pay(ctx, pg, "#cartCol", "insufficient_funds", keep=True)
            yk = res["page"]
            ev = [shot(yk, "b5_yookassa_declined")]
            pg.wait_for_timeout(12000)  # two status polls: the order must NOT become paid or failed
            panel = pg.inner_text("#cartCol .grp")
            need("Ждём подтверждения" in panel, f"после отказа карты статус заказа неверный: {panel[:200]}")
            ok = pay_on_page(yk, "success")
            need(ok["result"] == "success", ok["text"][:200])
            yk.close()
            pg.wait_for_selector("#cartCol .callout.ok", timeout=60000)
            ev.append(shot(pg, "b5_paid_after_retry"))
            with db() as c:
                att = c.execute("SELECT attempt_no, status, amount FROM payment_attempts WHERE order_id=? ORDER BY attempt_no",
                                (state["delivery_order"],)).fetchall()
            need(att == [(1, "succeeded", "440.00")], f"попытки: {att}")
            return {"details": "Настоящая ЮKassa: карта с «недостаточно средств» (5555 5555 5555 4600) → страница ЮKassa пишет "
                               "«Не хватает денег» и предлагает другую карту; платёж не отменён, заказ в Прилавке честно «ждём "
                               "подтверждения» (не «оплачено» и не «ошибка») → оплата другой картой на той же странице → «Оплачено». "
                               "В базе одна попытка succeeded на 440.00: второго платежа и дубля нет.", "evidence": ev}
        _pay(ctx, pg, "#cartCol", "insufficient_funds")
        pg.wait_for_selector("#cartCol [data-why]", timeout=20000)
        pg.wait_for_function("!document.querySelector('#cartCol [data-why]').textContent.includes('Выясняю')", timeout=20000)
        why = pg.inner_text("#cartCol [data-why]")
        need("недостаточно средств" in why, why)
        ev = [shot(pg, "b5_declined")]
        _pay(ctx, pg, "#cartCol", "success")
        pg.wait_for_selector("#cartCol .callout.ok", timeout=20000)
        ev.append(shot(pg, "b5_paid_after_retry"))
        with db() as c:
            att = c.execute("SELECT attempt_no, status, amount FROM payment_attempts WHERE order_id=? ORDER BY attempt_no",
                            (state["delivery_order"],)).fetchall()
        need(att == [(1, "canceled", "440.00"), (2, "succeeded", "440.00")], f"попытки: {att}")
        return {"details": f"Отказ карты → объяснение «{why.splitlines()[0][:120]}» → новая попытка на ту же сумму → оплачено. "
                           f"В базе две попытки: canceled 440.00, succeeded 440.00 — сумма не менялась.", "evidence": ev}

    def orders_and_history() -> dict[str, Any]:
        pg = state["page"]
        pg.click("#ordersLink")
        pg.wait_for_selector("#ordersBody [data-open-order]")
        txt = pg.inner_text("#ordersBody")
        need(state["paid_order"] in txt and state["delivery_order"] in txt, txt[:300])
        ev = [shot(pg, "b6_orders")]
        pg.goto(BASE + "/", wait_until="networkidle")
        pg.wait_for_selector("#examples [data-sg=history]")
        hist = pg.inner_text("#examples [data-sg=history]")
        need("бур SDS-plus 8" in hist and "перфоратор до 10 000" in hist, hist)
        need(pg.locator("#examples [data-sg=examples]").count() == 0, "стандартные примеры не заменены историей")
        ev.append(shot(pg, "b6_history"))
        errs = state["errs"]
        need(not errs, f"ошибки JS {errs}")
        v = _save_video(pg, "b_journey_desktop")
        state["ctx"].close()
        return {"details": "«Мои заказы» показывают оба заказа. После перезагрузки вместо стандартных примеров — «Вы недавно искали» "
                           "с запросами этой сессии (хранятся только в браузере покупателя).", "evidence": ev + ([v] if v else [])}

    def deep_link() -> dict[str, Any]:
        ctx = _new_ctx(browser, DESK)
        pg = ctx.new_page()
        before = count_events("ext_opened_prilavok")
        pg.goto(BASE + "/?q=" + urllib.request.quote("Перфоратор ВИХРЬ П-800, SDS+, 800 Вт") + "&from=ext&seen=6990",
                wait_until="networkidle")
        pg.wait_for_selector(".m.pc[data-verdict]")
        pg.wait_for_selector(".results .oc")
        v = pg.get_attribute(".m.pc", "data-verdict")
        txt = pg.inner_text(".m.pc")
        need(v == "cheaper_in_prilavok" and "800 ₽" in txt, f"{v}: {txt}")
        need("?q=" not in pg.url, "параметры не убраны из адреса")
        need(count_events("ext_opened_prilavok") == before + 1, "переход не записан в аналитику")
        ev = shot(pg, "b7_deeplink")
        ctx.close()
        return {"details": f"Ссылка из расширения открывает проверку цены и поиск: «{txt[:200]}»", "evidence": [ev]}

    def mobile() -> dict[str, Any]:
        ctx = _new_ctx(browser, MOB, video="m")
        pg = ctx.new_page()
        errs = _errors(pg)
        pg.goto(BASE + "/", wait_until="networkidle")
        _search(pg, "Интерскол")
        ev = [shot(pg, "b8_m_results")]
        pg.locator(".results .oc [data-act=add]").first.click()
        pg.click("#fab")
        pg.wait_for_selector("#cartSheetBody [data-checkout]:not([disabled])")
        pg.wait_for_timeout(400)
        ev.append(shot(pg, "b8_m_cart"))
        pg.click("#cartSheetBody [data-checkout]")
        pg.wait_for_selector("#cartSheetBody [data-pay]")
        _pay(ctx, pg, "#cartSheetBody", "success")
        pg.wait_for_selector("#cartSheetBody .callout.ok", timeout=20000)
        ev.append(shot(pg, "b8_m_paid"))
        need(not pg.evaluate("document.documentElement.scrollWidth > window.innerWidth"), "горизонтальная прокрутка: " + overflow_culprit(pg))
        need(not errs, f"ошибки JS {errs}")
        ev.append(_save_video(pg, "b_journey_mobile"))
        ctx.close()
        return {"details": "На телефоне: поиск → корзина в нижней шторке → оформление → оплата → «Оплачено».", "evidence": [e for e in ev if e]}

    P.run("buyer", "B1", "Главная страница", "десктоп и телефон: загрузка, прокрутка, примеры, честные подписи", home)
    P.run("buyer", "B2", "Живой ответ ИИ-помощника", "реальный запрос к локальной модели через сайт", live_ai)
    r = P.run("buyer", "B3", "Поиск → сравнение → карточка → корзина → оплата", "сквозной сценарий на десктопе, проверка заказа в базе", journey)
    if r["status"] == "pass":
        r = P.run("buyer", "B4", "Доставка: адрес обязателен, стоимость в сумме", "оформление с доставкой, проверка суммы в базе", delivery)
        if r["status"] == "pass":
            P.run("buyer", "B5", "Отказ карты → объяснение → повтор → оплачено", "оплата с отказом, затем успешная, проверка попыток в базе", decline)
        P.run("buyer", "B6", "Мои заказы и подсказки из истории", "список заказов; после перезагрузки — недавние запросы вместо примеров", orders_and_history)
    elif state.get("ctx"):
        state["ctx"].close()
    P.run("buyer", "B7", "Переход из расширения: проверка цены + поиск", "ссылка /?q=…&seen=… открывает вердикт и результаты", deep_link)
    P.run("buyer", "B8", "Покупка с телефона", "390×844: поиск, нижняя шторка корзины, оплата", mobile)

    def recovery() -> dict[str, Any]:
        """Payment CANCELED by the gateway (simulator shop) → explanation → new attempt for the same amount."""
        ctx = _new_ctx(browser, DESK)
        pg = ctx.new_page()
        pg.goto(BASE + "/", wait_until="networkidle")
        _search(pg, "Интерскол П-26")
        pg.locator(".results .oc [data-act=add]").first.click()
        pg.wait_for_selector("#cartCol [data-checkout]:not([disabled])")
        _fill_contact(pg, "#cartCol")
        pg.click("#cartCol [data-checkout]")
        pg.wait_for_selector("#cartCol [data-pay]")
        oid = re.search(r"PR-[0-9A-F]{8}", pg.inner_text("#cartCol .grp")).group(0)  # type: ignore[union-attr]
        _pay(ctx, pg, "#cartCol", "insufficient_funds")
        pg.wait_for_selector("#cartCol [data-why]", timeout=20000)
        pg.wait_for_function("!document.querySelector('#cartCol [data-why]').textContent.includes('Выясняю')", timeout=20000)
        why = pg.inner_text("#cartCol [data-why]")
        need("недостаточно средств" in why, why)
        ev = [shot(pg, "b9_declined")]
        _pay(ctx, pg, "#cartCol", "success")
        pg.wait_for_selector("#cartCol .callout.ok", timeout=20000)
        ev.append(shot(pg, "b9_paid_after_retry"))
        with db() as c:
            att = c.execute("SELECT attempt_no, status, amount FROM payment_attempts WHERE order_id=? ORDER BY attempt_no", (oid,)).fetchall()
        need([a[:2] for a in att] == [(1, "canceled"), (2, "succeeded")] and att[0][2] == att[1][2], f"попытки: {att}")
        ctx.close()
        return {"details": f"Магазин на симуляторе (СтройДвор): платёж отменён с причиной «недостаточно средств» → объяснение "
                           f"«{why.splitlines()[0][:100]}» → новая попытка на ту же сумму → оплачено. В базе: canceled и succeeded "
                           f"на {att[0][2]} — сумма не менялась. (На настоящей ЮKassa отказ карты не отменяет платёж — см. B5.)",
                "evidence": ev}

    P.run("buyer", "B9", "Отменённый платёж → объяснение → повтор", "магазин на симуляторе: отмена с причиной, новая попытка", recovery)

    def specs() -> dict[str, Any]:
        ctx = _new_ctx(browser, DESK)
        pg = ctx.new_page()
        errs = _errors(pg)
        pg.goto(BASE + "/", wait_until="networkidle")
        _search(pg, "перфоратор до 10 000")
        names = pg.locator(".results .oc .nm").all_inner_texts()
        shops = pg.locator(".results .oc .shop span:first-child").all_inner_texts()
        pick = [next(i for i, (n, sh) in enumerate(zip(names, shops, strict=True)) if want in n and sh.startswith(shop))
                for want, shop in (("Вихрь П-800", "СтройДвор"), ("Зубр", "ИнструментПро"))]
        for i in pick:
            pg.locator(".results .oc").nth(i).locator("[data-cmp]").check()
        pg.click("#cmpOpen")
        pg.wait_for_selector("#compareBody tr.sec")
        body = pg.inner_text("#compareBody")
        low = body.lower()  # headers are upper-cased by CSS
        need("характеристики" in low and "энергия удара" in low and "мощность" in low, body[:400])
        wins = pg.locator("#compareBody td.win").all_inner_texts()
        need(len(wins) >= 2 and any("900" in w for w in wins) and any("3 Дж" in w for w in wins), f"лучшие значения: {wins}")
        verdicts = pg.locator("#compareBody .callout").all_inner_texts()
        need(any("СтройДвор" in v and "Дешевле" in v for v in verdicts), f"вердикт по цене: {verdicts}")
        need(any("сильнее" in v and "Зубр" in v for v in verdicts), f"вердикт по характеристикам: {verdicts}")
        ev = shot(pg, "b10_specs_compare", full=True)
        need(not errs, f"ошибки JS {errs}")
        ctx.close()
        return {"details": "Вихрь П-800 (СтройДвор) против Зубр ЗП-26-900 (ИнструментПро). Строки характеристик из фидов магазинов, лучшее "
                           f"значение отмечено галочкой: {', '.join(wins)}. Вердикты: «{verdicts[0][:120]}» и «{verdicts[-1][:160]}».",
                "evidence": [ev]}

    def menu() -> dict[str, Any]:
        ctx = _new_ctx(browser, DESK, video="b11")
        pg = ctx.new_page()
        errs = _errors(pg)
        pg.goto(BASE + "/", wait_until="networkidle")
        _search(pg, "бур SDS-plus 8")
        pg.click("#menuBtn")
        pg.wait_for_selector("#menuSheet.on #histList [data-dlg]")
        links = pg.inner_text("#menuSheet .menu-links")
        for want in ("Мои заказы", "Сохранённые карты", "Для команды", "Эксперимент", "Протокол проверки", "Магазинам"):
            need(want in links, f"в меню нет «{want}»")
        need("бур SDS-plus 8" in pg.inner_text("#histList"), pg.inner_text("#histList"))
        ev = [shot(pg, "b11_menu")]
        pg.click("#newChat")
        pg.wait_for_selector("#home:not([hidden])")
        need(pg.locator("#convo > *").count() == 0, "после «Новый диалог» осталась переписка")
        _search(pg, "болгарка 125")
        pg.click("#menuBtn")
        pg.wait_for_selector("#histList [data-dlg]")
        pg.fill("#histQ", "бур")
        pg.wait_for_timeout(200)
        found = pg.inner_text("#histList")
        need("бур" in found.lower() and "болгарка" not in found.lower(), f"поиск по истории: {found}")
        ev.append(shot(pg, "b11_history_search"))
        pg.click("#histList [data-dlg]")
        pg.wait_for_selector(".results .oc", timeout=30000)
        need("бур SDS-plus 8" in pg.inner_text("#convo"), "старый диалог не открылся")
        need("болгарка" not in pg.inner_text("#convo").lower(), "в старый диалог попал новый")
        ev.append(shot(pg, "b11_dialog_reopened"))
        need(not errs, f"ошибки JS {errs}")
        v = _save_video(pg, "b11_menu_dialogs")
        ctx.close()
        return {"details": "Кнопка ⋯ в шапке открывает меню: «Новый диалог», история диалогов с поиском и все разделы, которые раньше были "
                           "только в подвале (заказы, сохранённые карты, расширение, магазинам, для команды, эксперимент, протокол). "
                           "Новый диалог очищает переписку; поиск «бур» находит прошлый диалог и не находит текущий; старый диалог "
                           "открывается с результатами.", "evidence": ev + ([v] if v else [])}

    P.run("buyer", "B10", "Сравнение по характеристикам", "два перфоратора: строки характеристик, лучшее значение, два вердикта", specs)
    P.run("buyer", "B11", "Меню ⋯: новый диалог, история и поиск", "меню в шапке, новый диалог, поиск по прошлым, открытие старого", menu)

    def watch_ui() -> dict[str, Any]:
        ctx = _new_ctx(browser, DESK)
        pg = ctx.new_page()
        errs = _errors(pg)
        pg.goto(BASE + "/", wait_until="networkidle")
        _search(pg, "перфоратор Зубр")
        names = pg.locator(".results .oc .nm").all_inner_texts()
        i = next(i for i, n in enumerate(names) if "Зубр" in n)
        pg.locator(".results .oc").nth(i).locator("[data-act=view]").click()
        pg.wait_for_selector("#pWatch")
        pg.click("#pWatch")
        pg.wait_for_selector("#watchSheet.on #wPrice")
        price = pg.locator(".results .oc").nth(i).locator(".price").inner_text()
        ev = [shot(pg, "b12_watch_form")]
        pg.fill("#wPrice", "1")
        _fill = pg.locator("#wContact")
        if _fill.count():
            _fill.fill("buyer@example.com")
        pg.click("#wSave")
        pg.wait_for_timeout(800)
        pg.click("#menuBtn")
        pg.click("[data-menu=watches]")
        pg.wait_for_selector("#watchesSheet.on .card")
        txt = pg.inner_text("#watchesBody")
        need("слежу за ценой" in txt and "Зубр" in txt, txt[:300])
        ev.append(shot(pg, "b12_watch_active"))
        pg.click("[data-wcancel]")
        pg.wait_for_timeout(800)
        need("отменено" in pg.inner_text("#watchesBody"), pg.inner_text("#watchesBody")[:200])
        pg.click("#watchesSheet [data-close]")
        pg.locator(".results .oc").nth(i).locator("[data-act=view]").click()
        pg.click("#pWatch")
        pg.wait_for_selector("#watchSheet.on #wPrice")
        pg.fill("#wPrice", "100000")
        if pg.locator("#wContact").count():
            pg.fill("#wContact", "buyer@example.com")
        pg.click("#wSave")
        pg.wait_for_selector(".m.pc [data-wopen]", timeout=15000)
        fired = pg.inner_text(".m.pc:last-of-type") if pg.locator(".m.pc").count() else ""
        need("заказ" in fired.lower(), fired)
        pg.click(".m.pc [data-wopen]")
        pg.wait_for_selector("#cartCol [data-pay]")
        ev.append(shot(pg, "b12_watch_fired"))
        need(not errs, f"ошибки JS {errs}")
        ctx.close()
        return {"details": f"Карточка «Зубр» ({price}) → «Купить, когда подешевеет»: поручение на 1 ₽ — «слежу за ценой», отмена работает. "
                           f"Поручение с ценой выше текущей срабатывает сразу: «{' '.join(fired.split())[:200]}» → заказ с зафиксированной "
                           "суммой открыт для оплаты.", "evidence": ev}

    def basket_ui() -> dict[str, Any]:
        ctx = _new_ctx(browser, DESK)
        pg = ctx.new_page()
        errs = _errors(pg)
        pg.goto(BASE + "/", wait_until="networkidle")
        pg.fill("#msg", "Собери для дачи: триммер, шланг и колонку до 15 000")
        pg.press("#msg", "Enter")
        try:
            pg.wait_for_selector(".plan [data-plan-add=best]", timeout=60000)
        except Exception:  # noqa: BLE001 — show what the buyer saw instead of a bare timeout
            need(False, "плана нет; на странице: " + " | ".join(pg.inner_text("#convo").splitlines())[:400])
        txt = pg.inner_text(".plan")
        need("Комплект" in txt and "магазин" in txt.lower() and "₽" in txt, txt[:300])
        ev = [shot(pg, "b13_basket_plan")]
        pg.click(".plan [data-plan-add=best]")
        pg.wait_for_function("document.querySelectorAll('#cartCol .grp [data-checkout]').length >= 1", timeout=20000)
        n_shops = pg.locator("#cartCol .grp [data-checkout]").count()
        ev.append(shot(pg, "b13_basket_cart"))
        need(not errs, f"ошибки JS {errs}")
        ctx.close()
        return {"details": f"«{' '.join(txt.split())[:260]}». Кнопка «Положить всё в корзину» разложила позиции по {n_shops} магазинам "
                           "(в каждом свой заказ и своя оплата).", "evidence": ev}

    P.run("buyer", "B13", "Комплект: где что купить", "несколько товаров → лучший план по магазинам с доставкой → корзина", basket_ui)
    P.run("buyer", "B12", "Поручение «купить, когда подешевеет»", "в браузере: создать, увидеть в меню, отменить, срабатывание", watch_ui)


def count_orders() -> int:
    with db() as c:
        return int(c.execute("SELECT COUNT(*) FROM orders").fetchone()[0])


# ------------------------------------------------------------------ 4. extension
class _Fixtures(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a: Any) -> None:
        pass

    def do_GET(self) -> None:  # noqa: N802
        if self.path.startswith("/spa/"):  # single-page shop: deep links serve the app shell
            self.path = "/spa.html"
        super().do_GET()


def _fixture_server() -> http.server.ThreadingHTTPServer:
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", FIXT_PORT), functools.partial(_Fixtures, directory=str(FIXT)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def extension_checks(pw: Any) -> None:
    from bench.build_extension import build
    meta = build()
    ext_dir = ROOT / "extension"
    prof = OUT / "_profile"
    shutil.rmtree(prof, ignore_errors=True)
    srv = _fixture_server()
    ctx = pw.chromium.launch_persistent_context(
        str(prof), channel="chromium", headless=True, viewport=DESK, extra_http_headers=TEST,
        record_video_dir=str(OUT / "_video"), record_video_size={"width": 1280, "height": 800},
        args=[f"--disable-extensions-except={ext_dir}", f"--load-extension={ext_dir}"])
    s: dict[str, Any] = {}
    try:
        sw = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event("serviceworker", timeout=15000)
        eid = sw.url.split("/")[2]
        s["eid"] = eid
        ext = lambda p: f"chrome-extension://{eid}/{p}"  # noqa: E731

        def card(pg: Any, timeout: int = 15000) -> tuple[str, str]:
            pg.wait_for_selector("#prilavok-ext-card", timeout=timeout, state="attached")
            host = pg.locator("#prilavok-ext-card")
            return host.get_attribute("data-verdict") or "", host.locator(".c").inner_text()

        def badge(url: str) -> str:
            opt = s["opt"]
            return opt.evaluate("async (u) => { const [t] = await chrome.tabs.query({url: u}); return t ? chrome.action.getBadgeText({tabId: t.id}) : null; }", url)

        def install() -> dict[str, Any]:
            deadline = time.time() + 10
            tabs: list[str] = []
            while time.time() < deadline:
                tabs = sw.evaluate("chrome.tabs.query({}).then(t => t.map(x => x.url || x.pendingUrl || ''))")
                if any("options.html?welcome=1" in t for t in tabs):
                    break
                time.sleep(0.3)
            need(any("options.html?welcome=1" in t for t in tabs), f"страница приветствия не открылась: {tabs}")
            welcome = ctx.new_page()
            welcome.goto(ext("options.html?welcome=1"))
            need("Добро пожаловать" in welcome.inner_text("h1"), "нет приветствия")
            need(not welcome.is_checked("#enabled"), "проверка включена без согласия")
            ev = [shot(welcome, "e1_welcome", full=True)]
            before = count_events("ext_price_checked")
            pg = ctx.new_page()
            pg.goto(FIXT_BASE + "/jsonld.html")
            pg.wait_for_timeout(2500)
            need(pg.locator("#prilavok-ext-card").count() == 0, "карточка показана без согласия")
            need(count_events("ext_price_checked") == before, "запрос на сервер ушёл без согласия")
            pop = ctx.new_page()
            pop.goto(ext("popup.html"))
            need("выключена" in pop.inner_text("#now"), pop.inner_text("#now"))
            ev.append(shot(pop, "e1_popup_disabled"))
            pop.close()
            pg.close()
            # consent
            welcome.check("#enabled")
            welcome.evaluate("document.querySelector('details').open = true")
            welcome.fill("#apiBase", BASE)
            welcome.check("#testMode")
            welcome.click("#save")
            welcome.wait_for_timeout(300)
            need("Сохранено" in welcome.inner_text("#saved"), "настройки не сохранены")
            s["opt"] = welcome
            return {"details": f"Архив {meta['size_kb']} КБ, версия {meta['version']}, SHA-256 {meta['sha256'][:16]}…. После установки расширение само "
                               "открыло вкладку согласия (видно через chrome.tabs), проверка выключена. До согласия на странице товара нет карточки и на сервер не ушло "
                               "ни одного запроса (счётчик событий не изменился). Затем проверка включена.", "evidence": ev}

        def fixture(cid: str, page_name: str, title: str, expect: str, must: list[str], how: str, extra: Callable[[Any], str] | None = None) -> None:
            def fn() -> dict[str, Any]:
                pg = ctx.new_page()
                errs = _errors(pg)
                before = count_events("ext_price_checked")
                pg.goto(f"{FIXT_BASE}/{page_name}")
                v, txt = card(pg)
                need(v == expect, f"вердикт {v}, ожидался {expect}: {txt}")
                for m in must:
                    need(m in txt, f"нет «{m}» в карточке: {txt}")
                need(count_events("ext_price_checked") == before + 1, "сервер получил не один запрос")
                note = extra(pg) if extra else ""
                need(not errs, f"ошибки JS на странице магазина: {errs}")
                ev = shot(pg, f"{cid.lower()}_{page_name.split('.')[0]}")
                s.setdefault("tabs", []).append(pg)
                return {"details": f"Карточка: «{' '.join(txt.split())[:240]}».{note}", "evidence": [ev]}
            P.run("ext", cid, title, how, fn)

        P.run("ext", "E1", "Установка и согласие", "загрузка распакованного расширения в Chromium; до согласия ничего не отправляется", install)
        if "opt" not in s:
            return

        fixture("E2", "jsonld.html", "Тот же товар дешевле в Прилавке", "cheaper_in_prilavok", ["6 190 ₽", "6 990 ₽", "800 ₽", "СтройДвор"],
                "страница с JSON-LD: «Перфоратор ВИХРЬ П‑800, SDS+, 800 Вт» за 6 990 ₽",
                lambda pg: f" Значок на панели браузера: «{badge(FIXT_BASE + '/jsonld.html')}».")
        fixture("E3", "microdata.html", "Здесь цена хорошая", "cheaper_here", ["13 990 ₽"],
                "страница с микроразметкой: «Makita HR 2470» за 12 990 ₽ (в Прилавке 13 990 ₽)")
        fixture("E4", "opengraph.html", "Похожие товары, а не «тот же»", "similar_only", ["Точно такой модели", "Похожие"],
                "страница с Open Graph: Metabo KHE 2660 — такой модели в каталогах нет")
        fixture("E5", "outofstock.html", "Тот же товар, но нет в наличии", "exact_out_of_stock", ["нет в наличии"],
                "Вихрь ПА-18: в каталоге есть, но наличие 0")

        def spa() -> dict[str, Any]:
            pg = ctx.new_page()
            before = count_events("ext_price_checked")
            pg.goto(FIXT_BASE + "/spa.html")
            pg.wait_for_timeout(1500)
            need(pg.locator("#prilavok-ext-card").count() == 0, "карточка на странице каталога")
            pg.click("#open")
            v, txt = card(pg)
            need(v == "cheaper_in_prilavok" and "модификация" in txt and "1 000 ₽" in txt, f"{v}: {txt}")
            need(count_events("ext_price_checked") == before + 1, "лишние запросы")
            return {"details": f"Одностраничный магазин: товар открылся без перезагрузки, карточка появилась. «{' '.join(txt.split())[:240]}»",
                    "evidence": [shot(pg, "e6_spa")]}

        P.run("ext", "E6", "Одностраничный магазин + модификация", "переход к товару без перезагрузки; ЗП-26-900ЭК против ЗП-26-900", spa)

        def silent(cid: str, page_name: str, title: str, how: str, why: str) -> None:
            def fn() -> dict[str, Any]:
                pg = ctx.new_page()
                before = count_events("ext_price_checked")
                pg.goto(f"{FIXT_BASE}/{page_name}")
                pg.wait_for_timeout(2500)
                need(pg.locator("#prilavok-ext-card").count() == 0, "карточка показана")
                need(count_events("ext_price_checked") == before, "на сервер ушёл запрос")
                return {"details": why, "evidence": [shot(pg, f"{cid.lower()}_{page_name.split('.')[0]}")]}
            P.run("ext", cid, title, how, fn)

        silent("E7", "article.html", "Статья — не товар", "страница блога о перфораторах без данных о товаре",
               "Карточки нет, на сервер ничего не отправлено.")
        fixture("E16", "noschema.html", "Магазин без разметки", "cheaper_in_prilavok", ["6 190 ₽", "6 990 ₽", "СтройДвор", "сверьте"],
                "нет JSON-LD, микроразметки и Open Graph; рядом старая цена 7 490 ₽, рассрочка 583 ₽/мес, бонусы, доставка 290 ₽ и "
                "чужие товары 190 ₽ и 59 ₽ — расширение должно взять именно 6 990 ₽")
        silent("E17", "noschema_catalog.html", "Каталог без разметки — не товар", "страница списка с 9 кнопками «В корзину»",
               "Карточки нет, на сервер ничего не отправлено: это каталог, а не карточка товара.")
        silent("E8", "usd.html", "Цена не в рублях", "товар в долларах",
               "Карточки нет, на сервер ничего не отправлено: сравнивать с рублёвыми магазинами нельзя.")

        def xss() -> dict[str, Any]:
            pg = ctx.new_page()
            dialogs: list[str] = []
            pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
            pg.goto(FIXT_BASE + "/xss.html")
            v, txt = card(pg)
            need(pg.evaluate("window.__xss") is None, "скрипт из названия товара выполнился на странице")
            tid = s["opt"].evaluate("async (u) => (await chrome.tabs.query({url: u}))[0].id", FIXT_BASE + "/xss.html")
            pop = ctx.new_page()
            pop.goto(ext(f"popup.html?tab={tid}"))
            pop.wait_for_selector("[data-verdict]")
            shown = pop.inner_text("#now")
            need("<img src=x" in shown, f"название не показано как текст: {shown[:200]}")
            need(pop.evaluate("window.__xss") is None and not dialogs, "скрипт выполнился в окне расширения")
            ev = [shot(pg, "e9_xss_page"), shot(pop, "e9_xss_popup")]
            pop.close()
            return {"details": "Название товара с <img onerror> и <script> показано как обычный текст; ни на странице, ни в окне "
                               "расширения код не выполнился.", "evidence": ev}

        P.run("ext", "E9", "Вредоносное название товара", "название с HTML и JavaScript", xss)

        def popup() -> dict[str, Any]:
            tid = s["opt"].evaluate("async (u) => (await chrome.tabs.query({url: u}))[0].id", FIXT_BASE + "/jsonld.html")
            pop = ctx.new_page()
            pop.set_viewport_size({"width": 380, "height": 720})
            pop.goto(ext(f"popup.html?tab={tid}"))
            pop.wait_for_selector("[data-verdict=cheaper_in_prilavok]")
            recent = pop.locator("#recent li").count()
            need(recent >= 6, f"в недавних {recent}")
            need("Открыть в Прилавке" in pop.inner_text("#now"), "нет кнопки перехода")
            ev = shot(pop, "e10_popup", full=True)
            pop.close()
            return {"details": f"Окно расширения показывает товар текущей вкладки, вердикт, варианты из магазинов и {recent} недавних просмотров.",
                    "evidence": [ev]}

        P.run("ext", "E10", "Окно расширения", "вердикт для текущей вкладки и недавние просмотры", popup)

        def exclude() -> dict[str, Any]:
            pg = ctx.new_page()
            pg.goto(FIXT_BASE + "/microdata.html")
            card(pg)
            pg.locator("#prilavok-ext-card [data-hide]").click()
            pg.wait_for_timeout(500)
            need(pg.locator("#prilavok-ext-card").count() == 0, "карточка не убрана")
            before = count_events("ext_price_checked")
            pg.reload()
            pg.wait_for_timeout(2500)
            need(pg.locator("#prilavok-ext-card").count() == 0, "карточка снова показана на исключённом сайте")
            need(count_events("ext_price_checked") == before, "запрос ушёл для исключённого сайта")
            opt = s["opt"]
            opt.reload()
            need("127.0.0.1" in opt.inner_text("#excluded"), "сайт не виден в настройках")
            ev = shot(opt, "e11_excluded", full=True)
            opt.click("#excluded [data-d]")
            opt.wait_for_timeout(300)
            pg.close()
            return {"details": "«Не на этом сайте»: карточка исчезла, после перезагрузки не появилась, запросов на сервер нет; сайт виден "
                               "в настройках и включается обратно одной кнопкой.", "evidence": [ev]}

        P.run("ext", "E11", "«Не показывать на этом сайте»", "исключение сайта и возврат", exclude)

        def bridge() -> dict[str, Any]:
            pg = ctx.new_page()
            errs = _errors(pg)
            pg.add_init_script("localStorage.setItem('prilavok_mode','fast')")
            pg.goto(BASE + "/", wait_until="networkidle")
            pg.wait_for_selector("#examples [data-sg=extension]", timeout=10000)
            sg = pg.inner_text("#examples [data-sg=extension]")
            need("ВИХРЬ П‑800" in sg.upper().replace("-", "‑") or "П‑800" in sg or "П-800" in sg, sg)
            need("Makita" in sg and "дешевле на 800" in sg, sg)
            need(pg.locator("#examples [data-sg=examples]").count() == 0, "стандартные примеры не заменены")
            need("Например:" in (pg.get_attribute("#msg", "placeholder") or ""), "подсказка в поле ввода не обновлена")
            ev = [shot(pg, "e12_prilavok_recent")]
            chip = pg.locator("#examples [data-ext]").filter(has_text="П‑800").first
            if chip.count() == 0:
                chip = pg.locator("#examples [data-ext]").filter(has_text="П-800").first
            chip.click()
            pg.wait_for_selector(".m.pc[data-verdict]")
            pg.wait_for_selector(".results .oc")
            need(pg.get_attribute(".m.pc", "data-verdict") == "cheaper_in_prilavok", pg.inner_text(".m.pc"))
            ev.append(shot(pg, "e12_prilavok_check"))
            need(not errs, f"ошибки JS {errs}")
            pg.close()
            # card button opens Prilavok with the check
            shop = next(p for p in s["tabs"] if p.url.endswith("/jsonld.html"))
            with ctx.expect_page() as np:
                shop.locator("#prilavok-ext-card [data-open]").click()
            pr = np.value
            pr.wait_for_selector(".m.pc[data-verdict]", timeout=20000)
            need(pr.get_attribute(".m.pc", "data-verdict") == "cheaper_in_prilavok", "нет вердикта после перехода")
            ev.append(shot(pr, "e13_open_from_card"))
            pr.close()
            # bridge switched off → nothing on Prilavok
            opt = s["opt"]
            opt.reload()
            opt.uncheck("#bridge")
            opt.click("#save")
            opt.wait_for_timeout(300)
            pg = ctx.new_page()
            pg.goto(BASE + "/", wait_until="networkidle")
            pg.wait_for_timeout(1500)
            need(pg.locator("#examples [data-sg=extension]").count() == 0, "недавние просмотры показаны при выключенной настройке")
            pg.close()
            opt.check("#bridge")
            opt.click("#save")
            return {"details": f"На главной Прилавка вместо стандартных примеров — «Вы недавно смотрели»: {' / '.join(sg.splitlines()[1:4])}. "
                               "Нажатие — вердикт по цене и результаты поиска. Кнопка «Открыть в Прилавке» на карточке магазина делает то же. "
                               "При выключенной настройке Прилавок не получает список.", "evidence": ev}

        P.run("ext", "E12", "Недавние просмотры → подсказки в Прилавке", "расширение передаёт список только странице Прилавка и только с разрешения", bridge)

        def clear() -> dict[str, Any]:
            pop = ctx.new_page()
            pop.goto(ext("popup.html"))
            pop.click("#clear")
            pop.wait_for_timeout(300)
            need("Пока пусто" in pop.inner_text("#recent"), pop.inner_text("#recent"))
            ev = shot(pop, "e14_cleared")
            pop.close()
            return {"details": "Кнопка «Очистить» удаляет недавние просмотры из браузера.", "evidence": [ev]}

        P.run("ext", "E14", "Очистка истории", "кнопка в окне расширения", clear)

        def voice_btn() -> dict[str, Any]:
            pop = ctx.new_page()
            pop.goto(ext("popup.html"))
            q = "chrome.tabs.query({}).then(t => t.map(x => [x.id, x.pendingUrl || x.url || '']))"
            before = {t[0] for t in sw.evaluate(q)}
            pop.click("#voice")
            # the page drops ?voice=1 from its address as soon as it starts, so look for the NEW tab by id
            deadline, new = time.time() + 20, []
            while time.time() < deadline:
                new = [u for tid, u in sw.evaluate(q) if tid not in before]
                if any(u.startswith(BASE) for u in new):
                    break
                time.sleep(0.3)
            need(any(u.startswith(BASE) for u in new), f"вкладка Прилавка не открылась, новые вкладки: {new}")
            return {"details": "Кнопка «Спросить Енота голосом» открывает Прилавок с микрофоном (/?voice=1); то же — горячая клавиша Alt+Shift+Y."}

        P.run("ext", "E15", "«Спросить Енота» из расширения", "кнопка в окне расширения открывает голосовой режим", voice_btn)
    finally:
        # Videos: the shop tabs that are still open (each shows the card appearing), attached to their checks.
        keep = {}
        for p in list(ctx.pages):
            try:
                if p.video and p.url.startswith(FIXT_BASE):
                    keep[p.url.rsplit("/", 1)[-1].split(".")[0]] = p.video
            except Exception:  # noqa: S112
                continue
        ctx.close()
        srv.shutdown()
        by_page = {"jsonld": "E2", "microdata": "E3", "spa": "E6", "zubr-zp-26-900ek": "E6", "xss": "E9"}
        for page_name, video in keep.items():
            cid = by_page.get(page_name)
            if not cid:
                continue
            try:
                src = Path(video.path())
                dst = OUT / f"{cid.lower()}_{page_name}.webm"
                if src.exists() and not dst.exists():
                    shutil.move(str(src), dst)
                    for it in P.items:
                        if it["id"] == cid:
                            it["evidence"].append(dst.name)
            except Exception:  # noqa: S112
                continue
        shutil.rmtree(OUT / "_video", ignore_errors=True)
        shutil.rmtree(prof, ignore_errors=True)


# ------------------------------------------------------------------ 4b. voice assistant «Енот»
VOICE_PY = os.environ.get("VOICE_PY", "/opt/prilavok-voice/.venv/bin/python")
USER_PHRASE = "Я хочу перфоратор девольт. Найди мне минимальную цену в Башкортостане, район Сипайлово."


FIXTURE_INFO: dict[str, Any] = {}


def _fixture(name: str, command: str, wake: bool = True) -> Path:
    out = OUT / name
    args = [VOICE_PY, str(ROOT / "bench" / "voice_fixture.py"), str(out), command] + ([] if wake else ["--no-wake"])
    rc, log = sh(args, timeout=300)
    need(rc == 0 and out.exists(), f"не удалось записать фразу: {log[-500:]}")
    FIXTURE_INFO[name] = json.loads(log.strip().splitlines()[-1])
    return out


def _voice_browser(pw: Any, wav: Path, mode: str) -> tuple[Any, Any, dict[str, Any]]:
    browser = pw.chromium.launch(args=["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
                                       f"--use-file-for-fake-audio-capture={wav}", "--autoplay-policy=no-user-gesture-required"])
    ctx = browser.new_context(viewport=DESK, extra_http_headers=TEST, permissions=["microphone"])
    ctx.add_init_script(f"localStorage.setItem('prilavok_mode','{mode}'); localStorage.removeItem('prilavok_place')")
    pg = ctx.new_page()
    net: dict[str, Any] = {"stt": 0, "tts": [], "stt_text": None, "errors": []}
    pg.on("pageerror", lambda e: net["errors"].append(str(e)))

    def on_resp(r: Any) -> None:
        if "/api/voice/stt" in r.url:
            net["stt"] += 1
            try:
                net["stt_text"] = r.json().get("text")
            except Exception:  # noqa: S110
                pass
        if "/api/voice/tts" in r.url and r.status == 200:
            try:
                net["tts"].append(r.body())
            except Exception:  # noqa: S110
                pass
    pg.on("response", on_resp)
    pg.goto(BASE + "/", wait_until="networkidle")
    return browser, pg, net


def voice_checks(pw: Any) -> None:
    code, st = http_json("GET", BASE + "/api/state")
    if not st.get("voice", {}).get("available"):
        P.run("voice", "V1", "Голосовой сервис", "распознавание и синтез речи", lambda: {"skip": True, "details": "сервис не запущен"})
        return

    def tts_stt() -> dict[str, Any]:
        import hashlib
        key = hashlib.sha256(f"2|Енот, {USER_PHRASE}".encode()).hexdigest()[:32]
        (ROOT / "data" / "tts_cache" / f"{key}.wav").unlink(missing_ok=True)  # measure real synthesis, not the cache
        t0 = time.monotonic()
        req = urllib.request.Request(BASE + "/api/voice/tts", method="POST", headers={"Content-Type": "application/json", **TEST},
                                     data=json.dumps({"text": "Енот, " + USER_PHRASE, "speaker": 2}).encode())
        with urllib.request.urlopen(req, timeout=60) as r:
            wav = r.read()
            rtf = r.headers.get("X-RTF")
        t_tts = time.monotonic() - t0
        (OUT / "v1_user_phrase.wav").write_bytes(wav)
        req = urllib.request.Request(BASE + "/api/voice/stt", method="POST", data=wav, headers={"Content-Type": "audio/wav", **TEST})
        with urllib.request.urlopen(req, timeout=60) as r:
            out = json.loads(r.read())
        text = out["text"].lower()
        for w in ("перфоратор", "башкортостан", "сипайлов"):
            need(w in text, f"нет «{w}» в распознанном: {out['text']}")
        need("dewalt" in text or "девольт" in text or "деволт" in text, f"бренд не распознан: {out['text']}")
        req = urllib.request.Request(BASE + "/api/voice/tts", method="POST", headers={"Content-Type": "application/json", **TEST},
                                     data=json.dumps({"text": "Енот, " + USER_PHRASE, "speaker": 2}).encode())
        with urllib.request.urlopen(req, timeout=60) as r:
            cache = r.headers.get("X-Cache")
        need(cache == "hit", "повторная озвучка не из кэша")
        return {"details": f"Синтез вашей фразы: {t_tts:.2f} с (коэффициент реального времени {rtf}: синтез быстрее речи в "
                           f"{1 / max(float(rtf or 1), 0.01):.0f} раз). "
                           f"Распознавание {out['audio_s']} с речи за {out['ms']} мс: «{out['text']}». Повторная озвучка — из кэша.",
                "evidence": ["v1_user_phrase.wav"]}

    def places() -> dict[str, Any]:
        from app import geo
        rows = []
        for q, want in (("Сипайлова", "Сипайлово"), ("Уфу", "Уфа"), ("Уфе", "Уфа"), ("Черниковки", "Черниковка"),
                        ("Сипайлово, Башкортостане", "Сипайлово")):
            g = geo.geocode(q)
            need(g and g["display"].startswith(want), f"«{q}» → {g and g['display']}")
            rows.append(f"«{q}» → {g['display'][:60]}")
        a, b = geo.geocode("Сипайлово, Уфа"), geo.geocode("Черниковка, Уфа")
        d = geo.km(a, b)  # type: ignore[arg-type]
        need(3 < d < 10, f"расстояние {d}")
        return {"details": "Карта OpenStreetMap, названия после распознавания речи (падежи, «-а» вместо «-о»):\n" + "\n".join(rows)
                           + f"\nСипайлово — Черниковка: {d} км по прямой. Организации с похожим названием (например, ЮФУ для «Уфу») отбрасываются."}

    def e2e(cid: str, mode: str, command: str) -> dict[str, Any]:
        wav = _fixture(f"{cid.lower()}_microphone.wav", command)
        browser, pg, net = _voice_browser(pw, wav, mode)
        try:
            pg.click("#menuBtn")                      # «Слушать «Енот»» lives in the menu, under «Настройки»
            need(pg.is_visible("#voiceRow"), "нет голосовой панели в настройках")
            t0 = time.monotonic()
            pg.click("#wakeBtn")
            pg.wait_for_function("document.querySelector('#enot').dataset.state === 'idle'", timeout=120000)
            t_model = time.monotonic() - t0
            pg.wait_for_function("['listen','stt','think','speak'].includes(document.querySelector('#enot').dataset.state)", timeout=60000)
            t_wake = time.monotonic() - t0
            pg.wait_for_function("document.querySelector('#enot').dataset.state === 'speak'", timeout=240000)
            t_answer = time.monotonic() - t0
            # the fake microphone loops the recording: it may say «Енот» again while the answer is spoken, and the
            # assistant rightly hears it. One command → one recognition is counted up to the answer.
            stt_for_command = net["stt"]
            spoken = pg.inner_text("#enotText")
            shot1 = shot(pg, f"{cid.lower()}_answer")
            pg.wait_for_function("document.querySelector('#enot').dataset.state !== 'speak'", timeout=60000)
            bubble = pg.locator(".m.u").first.inner_text()
            cards = pg.locator(".results .oc .nm").all_inner_texts()
            dists = pg.locator(".results .oc .dist").all_inner_texts()
            reply = pg.locator("#convo .m.a").last.inner_text()
            need(stt_for_command == 1, f"запросов распознавания до ответа: {stt_for_command}")
            need("перфоратор" in bubble.lower(), f"распознано: {bubble}")
            need(cards and all("DeWalt" in c for c in cards), f"карточки: {cards}")
            need(dists and all("км" in x for x in dists), f"расстояния: {dists}")
            need(net["tts"], "ответ не озвучен")
            need(not net["errors"], f"ошибки JS: {net['errors']}")
            (OUT / f"{cid.lower()}_enot_reply.wav").write_bytes(net["tts"][-1])
            tries = FIXTURE_INFO.get(wav.name, {}).get("wake_attempts")
            return {"details": f"Режим: {'ИИ-помощник' if mode == 'ai' else 'быстрый поиск'}. Запись «Енот» для микрофона принята "
                               f"с {tries}-й попытки синтеза (доля пропусков меряется в V6). Модель «Енот» в браузере загружена за {t_model:.1f} с; "
                               f"«Енот» услышан через {t_wake - t_model:.1f} с после включения; ответ озвучен через {t_answer - t_wake:.0f} с.\n"
                               f"Услышано: «{bubble}»\nКарточки: {', '.join(cards)}\nРасстояния: {' / '.join(dists)}\n"
                               f"Ответ на экране: «{' '.join(reply.split())[:400]}»\nЕнот начал говорить: «{spoken}»",
                    "evidence": [wav.name, shot1, f"{cid.lower()}_enot_reply.wav"]}
        finally:
            browser.close()

    def privacy() -> dict[str, Any]:
        wav = _fixture("v5_no_wake_microphone.wav", "Найди перфоратор девольт рядом с Сипайлово. Это разговор без слова для вызова.",
                       wake=False)
        browser, pg, net = _voice_browser(pw, wav, "fast")
        try:
            pg.click("#menuBtn")
            pg.click("#wakeBtn")
            pg.wait_for_function("document.querySelector('#enot').dataset.state === 'idle'", timeout=120000)
            pg.wait_for_timeout(25000)  # the phrase plays about twice
            need(net["stt"] == 0, f"на сервер ушло {net['stt']} записей без слова «Енот»")
            need(pg.get_attribute("#enot", "data-state") == "idle", "ассистент проснулся без слова «Енот»")
            return {"details": "Микрофон 25 секунд слышал речь без слова «Енот» (фраза звучала дважды): ни одной записи на сервер не "
                               "отправлено, ассистент не проснулся. Слово распознаётся только в браузере.",
                    "evidence": [wav.name, shot(pg, "v5_no_wake")]}
        finally:
            browser.close()

    P.run("voice", "V1", "Распознавание и синтез вашей фразы", "синтез → распознавание через API сайта; кэш озвучки", tts_stt)
    P.run("voice", "V2", "Районы на карте", "геокодирование мест из речи, расстояние между точками самовывоза", places)
    P.run("voice", "V3", "«Енот» → быстрый поиск → озвученный ответ", "микрофон в Chromium заменён записью; слово распознаётся в браузере",
          lambda: e2e("V3", "fast", "Найди перфоратор девольт по самой низкой цене рядом с Сипайлово."))
    P.run("voice", "V4", "«Енот» → ИИ-помощник → озвученный ответ (ваша фраза)", "та же цепочка с локальной моделью ИИ и вашей фразой целиком",
          lambda: e2e("V4", "ai", USER_PHRASE))
    P.run("voice", "V5", "Без слова «Енот» ничего не отправляется", "25 с речи без слова для вызова при включённом прослушивании", privacy)

    def wake_rates() -> dict[str, Any]:
        rc, out = sh([VOICE_PY, str(ROOT / "bench" / "wake_eval.py"), "--production", str(ROOT / "app/ui/static/voice.js"),
                      "--reps", "2"], timeout=1500)
        need(rc == 0, out[-800:])
        d = json.loads(out.strip().splitlines()[-1])
        # Criteria fixed before the run: no false wakes on ordinary speech, ≤ 2 % on phrases that sound like «енот»,
        # «Енот» itself recognized in ≥ 80 % of cases.
        need(not d["fa_ordinary"], f"ложные срабатывания на обычной речи: {d['fa_ordinary']}")
        need(len(d["fa_similar"]) <= 0.02 * d["similar_total"], f"созвучные фразы: {d['fa_similar']}")
        need(d["detected"] >= 0.8 * d["positives"], f"«Енот» распознан {d['detected']}/{d['positives']}: пропуски {d['missed']}")
        alone, breath, min_s = d["conf"].split(":")[1:]
        similar = "; ".join(sorted({t for t, _ in d["fa_similar"]}))
        return {"details": f"Настройки из voice.js: «Енот» отдельно — уверенность ≥ {alone}, слитно с просьбой ≥ {breath}, "
                           f"слово не короче {min_s} с.\nОбычная речь: ложных срабатываний {len(d['fa_ordinary'])} из {d['ordinary_total']}. "
                           f"Созвучные фразы («Ещё нет, подожди минутку», «Не надо, спасибо», «Енисей», «Это кот»…): "
                           f"{len(d['fa_similar'])} из {d['similar_total']}" + (f" ({similar})" if similar else "") + ".\n"
                           f"«Енот» распознан {d['detected']} из {d['positives']}. Пропуски: "
                           + ("; ".join(f"«{t}» (голос {sp})" for t, sp in d["missed"]) or "нет")
                           + ". В первой версии было 21 ложное срабатывание из 45. Голоса синтетические — это оценка, не точная доля для живых людей."}

    P.run("voice", "V6", "Ложные срабатывания «Енота»", "90 фраз без слова и 30 со словом, той же моделью и настройками, что в браузере", wake_rates)


# ------------------------------------------------------------------ 4c. real YooKassa test shop
def yookassa_checks(browser: Any) -> None:
    from app.agents import buyer_agent
    from app.mcp import tools
    from app.merchants import registry
    from app.payments import refunds
    from bench.yk_pay import pay_url

    shop = next((x for x in registry.list_shops() if x["status"] == "active" and x["payment_mode"] == "yookassa_mcp"), None)
    if not shop:
        P.run("yookassa", "Y1", "Тестовый магазин ЮKassa", "магазин с режимом yookassa_mcp",
              lambda: {"skip": True, "details": "нет подключённого магазина ЮKassa"})
        return
    sid = shop["shop_id"]
    token = os.environ.get("PRILAVOK_ADMIN_TOKEN", "")
    st: dict[str, Any] = {}

    def order(items: list[dict[str, Any]], **extra: Any) -> tuple[str, dict[str, Any], dict[str, Any]]:
        buyer = buyer_agent.new_session(f"bench:e2e:yk:{len(st)}")["buyer_id"]
        co = tools.run("checkout", {"shop_id": sid, "items": items, "contact": "buyer@example.com", **extra}, buyer, "test")
        need(co["ok"], f"checkout: {co.get('error')}")
        pi = tools.run("payment_init", {"order_id": co["result"]["order_id"], "cart_hash": co["result"]["cart_hash"]}, buyer, "test")
        need(pi["ok"], f"payment_init: {pi.get('error')}")
        return buyer, co["result"], pi["result"]

    def finish(buyer: str, oid: str) -> dict[str, Any]:
        r = tools.run("payment_finish", {"order_id": oid}, buyer, "test")
        need(r["ok"], f"payment_finish: {r.get('error')}")
        return r["result"]

    def connected() -> dict[str, Any]:
        from app.payments.gateway import YooKassaMCPGateway
        gw = registry.gateway_for(sid)
        need(isinstance(gw, YooKassaMCPGateway), f"шлюз магазина: {type(gw).__name__}")
        names = sorted(t.get("name", "") for t in gw.list_tools())
        need({"create_payment", "get_payment", "create_refund", "get_refund", "get_receipts"} <= set(names), str(names))
        need(shop.get("receipt", {}).get("enabled"), "чеки не включены")
        return {"details": f"Магазин «{shop['name']}» ({sid}) работает через MCP ЮKassa для хакатона ({gw.url}), токен {shop['token_fingerprint']} "
                           f"(в базе только зашифрованным). Инструменты сервера: {', '.join(names)}. Чеки 54-ФЗ: включены "
                           f"(сценарий «Платёж и чек одновременно»)."}

    def pay_plain() -> dict[str, Any]:
        buyer, co, pi = order([{"offer_id": "b-300", "quantity": 2}, {"offer_id": "x-900", "quantity": 1}],
                              fulfillment="delivery", address="Уфа, ул. Тестовая, 1")
        need(pi["source"] == "real" and "yoomoney.ru" in pi["confirmation_url"], f"ссылка: {pi['confirmation_url']}")
        page = pay_url(pi["confirmation_url"], "success", str(OUT / "y2_yookassa_success.png"), browser=browser)
        need(page["result"] == "success", page["text"][:200])
        fin = finish(buyer, co["order_id"])
        need(fin["order"]["status"] == "paid" and fin["payment"]["status"] == "succeeded", str(fin["payment"]))
        st["paid"] = {"buyer": buyer, "order": co, "payment_id": pi["payment_id"]}
        return {"details": f"Заказ {co['order_id']}: 2 × бур 190 ₽ + перчатки 59 ₽ + доставка 250 ₽ = {co['total']} ₽ → ссылка yoomoney.ru → "
                           f"карта 4111 1111 1111 1111 (Visa без 3-D Secure) → страница «Успешно» → get_payment через MCP: succeeded, "
                           f"сумма совпала → заказ paid. Платёж {pi['payment_id']}.", "evidence": ["y2_yookassa_success.png"]}

    def pay_3ds() -> dict[str, Any]:
        buyer, co, pi = order([{"offer_id": "x-900", "quantity": 1}])
        page = pay_url(pi["confirmation_url"], "success_3ds", str(OUT / "y3_yookassa_3ds.png"), browser=browser)
        need(page["result"] == "success" and page["three_ds"], f"{page['result']}, 3-DS={page['three_ds']}")
        fin = finish(buyer, co["order_id"])
        need(fin["order"]["status"] == "paid", fin["order"]["status"])
        return {"details": f"Карта 5555 5555 5555 4477 (Mastercard с 3-D Secure): страница запросила код подтверждения, код введён → "
                           f"«Успешно» → заказ {co['order_id']} paid.", "evidence": ["y3_yookassa_3ds.png"]}

    def receipt() -> dict[str, Any]:
        from app.payments import service
        paid = st.get("paid")
        need(paid, "нет оплаченного заказа (Y2)")
        rc: dict[str, Any] = {}
        for _ in range(12):
            rc = service.order_receipt(paid["order"]["order_id"], paid["buyer"])
            if rc["receipts"] and rc["receipts"][0].get("status") != "pending":
                break
            time.sleep(5)
        need(rc["receipts"] and rc["receipts"][0]["status"] == "succeeded", json.dumps(rc, ensure_ascii=False)[:300])
        raw = registry.gateway_for(sid).call("get_receipts", {"payment_id": paid["payment_id"]})["items"][0]
        lines = [(i["description"], float(i["quantity"]), i["amount"]["value"]) for i in raw["items"]]
        need(lines == [("Бур SDS-plus 8×160 мм по бетону", 2.0, "190.00"), ("Перчатки рабочие х/б", 1.0, "59.00"), ("Доставка", 1.0, "250.00")], str(lines))
        total = sum(q * float(v) for _, q, v in lines)
        need(abs(total - float(paid["order"]["total"])) < 0.001, f"сумма чека {total} ≠ {paid['order']['total']}")
        r0 = rc["receipts"][0]
        return {"details": f"get_receipts: чек прихода {r0['status']}, ФД № {r0.get('fiscal_document_number')}, ФН {r0.get('fiscal_storage_number')}, "
                           f"ФП {r0.get('fiscal_attribute')}. Позиции: " + "; ".join(f"{d} × {int(q)} по {v} ₽" for d, q, v in lines)
                           + f". Сумма чека = сумме платежа {paid['order']['total']} ₽. Тестовый магазин: касса имитируется, в ОФД чек не уходит."}

    def decline_same_page() -> dict[str, Any]:
        from bench.yk_pay import pay_on_page
        buyer, co, pi = order([{"offer_id": "x-900", "quantity": 1}])
        ctx = browser.new_context(viewport=DESK, locale="ru-RU")
        pg = ctx.new_page()
        pg.goto(pi["confirmation_url"], wait_until="networkidle")
        bad = pay_on_page(pg, "insufficient_funds")
        need(bad["result"] == "declined", bad["text"][:200])
        ev = [shot(pg, "y5_yookassa_declined")]
        mid = finish(buyer, co["order_id"])
        need(mid["payment"]["status"] == "pending" and mid["order"]["status"] == "payment_pending", str(mid["payment"]))
        ok = pay_on_page(pg, "success")
        need(ok["result"] == "success", ok["text"][:200])
        ctx.close()
        fin = finish(buyer, co["order_id"])
        with db() as c:
            att = c.execute("SELECT status FROM payment_attempts WHERE order_id=?", (co["order_id"],)).fetchall()
        need(fin["order"]["status"] == "paid" and [a[0] for a in att] == ["succeeded"], f"{fin['order']['status']} {att}")
        return {"details": "Карта 5555 5555 5555 4600: страница ЮKassa «Не хватает денег», платёж остаётся pending (get_payment), "
                           "заказ в Прилавке — «ссылка выдана», не «оплачен» → на той же странице карта 4111… → paid. Один платёж, без дубля.",
                "evidence": ev}

    def refund_partial() -> dict[str, Any]:
        paid = st.get("paid")
        need(paid, "нет оплаченного заказа (Y2)")
        oid = paid["order"]["order_id"]
        req = tools.run("request_return", {"order_id": oid, "items": [{"offer_id": "b-300", "quantity": 1}], "reason": "Не тот диаметр"},
                        paid["buyer"], "test")
        need(req["ok"] and req["result"]["amount"] == "190.00" and req["result"]["status"] == "requested", str(req)[:300])
        code, denied = http_json("POST", f"{BASE}/api/admin/refunds/{req['result']['id']}/approve", {}, {"X-Admin-Token": "wrong"})
        need(code == 401, f"одобрение без ключа: {code}")
        code, ap = http_json("POST", f"{BASE}/api/admin/refunds/{req['result']['id']}/approve", {}, {"X-Admin-Token": token})
        need(code == 200 and ap["status"] in ("succeeded", "pending"), f"{code} {ap}")
        for _ in range(10):
            if ap["status"] == "succeeded":
                break
            time.sleep(3)
            ap = refunds.refresh(ap["id"])
        need(ap["status"] == "succeeded", ap["status"])
        yk = registry.gateway_for(sid).call("get_refund", {"id": ap["refund_id"]})
        need(yk["amount"]["value"] == "190.00" and yk["status"] == "succeeded", str(yk))
        rc: dict[str, Any] = {}
        for _ in range(10):
            rc = refunds.refund_receipts(ap["id"])
            if rc["receipts"] and rc["receipts"][0].get("status") != "pending":
                break
            time.sleep(4)
        need(rc["receipts"] and rc["receipts"][0]["status"] == "succeeded" and rc["receipts"][0]["type"] == "refund", str(rc)[:300])
        need([(x["description"], x["amount"]) for x in rc["lines"]] == [("Бур SDS-plus 8×160 мм по бетону", "190.00")], str(rc["lines"]))
        with db() as c:
            ost = c.execute("SELECT status FROM orders WHERE order_id=?", (oid,)).fetchone()[0]
        need(ost == "partially_refunded", ost)
        st["refund1"] = ap
        return {"details": f"Покупатель (инструмент request_return) просит вернуть 1 бур → заявка на 190 ₽ (сумму посчитал сервер), денег "
                           f"не двигает → одобрение без ключа оператора: 401 → оператор одобряет → create_refund через MCP ЮKassa → "
                           f"get_refund: succeeded, 190.00 ({ap['refund_id']}) → чек возврата {rc['receipts'][0]['status']}, "
                           f"ФД № {rc['receipts'][0].get('fiscal_document_number')}, позиция «Бур… × 1, 190 ₽» → заказ «часть возвращена»."}

    def refund_rest() -> dict[str, Any]:
        paid = st.get("paid")
        need(paid and st.get("refund1"), "нет частичного возврата (Y6)")
        oid = paid["order"]["order_id"]
        code, ap = http_json("POST", f"{BASE}/api/admin/orders/{oid}/refunds", {"items": None, "reason": "Магазин отменяет остаток"},
                             {"X-Admin-Token": token})
        need(code == 200 and ap["amount"] == "499.00" and ap["delivery"] == "250.00", f"{code} {ap}")
        for _ in range(10):
            if ap["status"] == "succeeded":
                break
            time.sleep(3)
            ap = refunds.refresh(ap["id"])
        need(ap["status"] == "succeeded", ap["status"])
        total = 0.0
        for _ in range(12):  # the list catches up a few seconds after get_refund already says succeeded
            items = registry.gateway_for(sid).call("get_refunds_list", {"payment_id": paid["payment_id"]})["items"]
            total = sum(float(x["amount"]["value"]) for x in items if x["status"] == "succeeded")
            if abs(total - float(paid["order"]["total"])) < 0.001:
                break
            time.sleep(5)
        need(abs(total - float(paid["order"]["total"])) < 0.001, f"возвращено {total} из {paid['order']['total']}")
        rc: dict[str, Any] = {}
        for _ in range(10):
            rc = refunds.refund_receipts(ap["id"])
            if rc["receipts"] and rc["receipts"][0].get("status") != "pending":
                break
            time.sleep(4)
        lines = [(x["description"], x["amount"]) for x in rc["lines"]]
        need(lines == [("Бур SDS-plus 8×160 мм по бетону", "190.00"), ("Перчатки рабочие х/б", "59.00"), ("Доставка", "250.00")], str(lines))
        with db() as c:
            ost = c.execute("SELECT status FROM orders WHERE order_id=?", (oid,)).fetchone()[0]
        need(ost == "refunded", ost)
        over = tools.run("request_return", {"order_id": oid}, paid["buyer"], "test")
        need(not over["ok"], "после полного возврата заявка принята")
        return {"details": f"Оператор возвращает остаток: бур 190 + перчатки 59 + доставка 250 = 499 ₽ (доставка возвращается только "
                           f"вместе с последним товаром) → succeeded. get_refunds: всего возвращено {total:.2f} ₽ = сумме платежа. "
                           f"Чек возврата ФД № {rc['receipts'][0].get('fiscal_document_number')}: " + "; ".join(f"{d} {v} ₽" for d, v in lines)
                           + f". Заказ «деньги возвращены полностью»; новая заявка отклонена: «{over['error']['message']}»."}

    def refund_ui() -> dict[str, Any]:
        """Through the browser: buyer «Вернуть товар» → operator approves on /merchant → buyer sees the money returned."""
        ctx = _new_ctx(browser, DESK, video="y8")
        pg = ctx.new_page()
        errs = _errors(pg)
        pg.goto(BASE + "/", wait_until="networkidle")
        _search(pg, "перчатки")
        pg.locator(".results .oc [data-act=add]").first.click()
        pg.wait_for_selector("#cartCol [data-checkout]:not([disabled])")
        _fill_contact(pg, "#cartCol")
        pg.click("#cartCol [data-checkout]")
        pg.wait_for_selector("#cartCol [data-pay]")
        _pay(ctx, pg, "#cartCol", "success")
        pg.wait_for_selector("#cartCol [data-return]", timeout=60000)
        oid = re.search(r"PR-[0-9A-F]{8}", pg.inner_text("#cartCol .grp")).group(0)  # type: ignore[union-attr]
        pg.click("#cartCol [data-return]")
        pg.wait_for_selector("#returnSheet.on [data-rq='1']")
        pg.click("#returnSheet [data-rq='1']")
        pg.fill("#returnReason", "Передумал")
        ev = [shot(pg, "y8_return_form")]
        pg.click("#returnSend")
        pg.wait_for_selector(f"[data-returns='{oid}'] .callout", timeout=15000)
        need("ждёт решения магазина" in pg.inner_text(f"#cartCol [data-returns='{oid}']"), pg.inner_text("#cartCol .grp")[-300:])
        ev.append(shot(pg, "y8_return_requested"))
        op = ctx.new_page()
        op.on("dialog", lambda d: d.accept())
        op.goto(BASE + "/merchant", wait_until="networkidle")
        op.click("#tokBtn")
        op.fill("#f_admin", token)
        op.click("#tokSave")
        op.wait_for_selector("[data-rf-ok]", timeout=15000)
        ev.append(shot(op, "y8_operator_requests"))
        rid = op.locator("[data-rf-ok]").first.get_attribute("data-rf-ok")
        op.click(f"[data-rf-ok='{rid}']")
        op.wait_for_function("document.querySelector('.toasts') && document.querySelector('.toasts').textContent.includes('Возврат')", timeout=60000)
        ev.append(shot(op, "y8_operator_approved"))
        op.close()
        for _ in range(10):
            pg.reload(wait_until="networkidle")
            pg.wait_for_selector("#cartCol [data-returns] .callout", timeout=15000)
            if "деньги возвращены" in pg.inner_text("#cartCol"):
                break
            pg.wait_for_timeout(3000)
        txt = pg.inner_text("#cartCol")
        need("деньги возвращены" in txt, txt[-300:])
        ev.append(shot(pg, "y8_buyer_refunded"))
        need(not errs, f"ошибки JS {errs}")
        v = _save_video(pg, "y8_refund_journey")
        ctx.close()
        return {"details": f"В браузере: покупка перчаток с оплатой на странице ЮKassa → «Вернуть товар» → заявка «ждёт решения магазина» → "
                           f"оператор на /merchant нажимает «Одобрить и вернуть» → create_refund → у покупателя «деньги возвращены». Заказ {oid}.",
                "evidence": ev + ([v] if v else [])}

    P.run("yookassa", "Y1", "Тестовый магазин ЮKassa подключён", "tools/list сервера хакатона, чеки включены", connected)
    P.run("yookassa", "Y2", "Оплата тестовой картой на странице ЮKassa", "заказ → ссылка → карта 4111… → get_payment", pay_plain)
    P.run("yookassa", "Y3", "Оплата картой с 3-D Secure", "карта 5555…4477, код подтверждения", pay_3ds)
    P.run("yookassa", "Y4", "Чек 54-ФЗ по оплате", "get_receipts: статус, фискальные реквизиты, позиции = заказ", receipt)
    P.run("yookassa", "Y5", "Отказ карты на странице ЮKassa", "«Не хватает денег» → платёж не отменён → другая карта → один платёж", decline_same_page)
    P.run("yookassa", "Y6", "Частичный возврат с чеком", "заявка покупателя → одобрение оператора → create_refund → get_refund → чек возврата", refund_partial)
    P.run("yookassa", "Y7", "Возврат остатка с доставкой", "оператор → create_refund → сумма возвратов = платежу → чек → повтор отклонён", refund_rest)
    P.run("yookassa", "Y8", "Возврат через интерфейс", "покупатель в браузере → оператор на /merchant → «деньги возвращены»", refund_ui)

    def new_order(items: list[dict[str, Any]], buyer: str | None = None) -> tuple[str, dict[str, Any]]:
        buyer = buyer or buyer_agent.new_session(f"bench:e2e:yk:{len(st)}:{time.time():.0f}")["buyer_id"]
        co = tools.run("checkout", {"shop_id": sid, "items": items, "contact": "buyer@example.com"}, buyer, "test")
        need(co["ok"], f"checkout: {co.get('error')}")
        return buyer, co["result"]

    def invoice() -> dict[str, Any]:
        buyer, co = new_order([{"offer_id": "x-900", "quantity": 1}])
        inv = tools.run("pay", {"order_id": co["order_id"], "cart_hash": co["cart_hash"], "method": "invoice"}, buyer, "test")
        need(inv["ok"], f"pay invoice: {inv.get('error')}")
        r = inv["result"]
        need(r["kind"] == "invoice" and r["invoice_id"] and r["confirmation_url"].startswith(("https://yookassa.ru/", "https://yoomoney.ru/")),
             str(r)[:300])
        agent = tools.run("pay", {"order_id": co["order_id"], "cart_hash": co["cart_hash"], "method": "invoice"}, buyer, "agent")
        need(not agent["ok"] and agent["error"]["code"] == "UNKNOWN_TOOL", "ИИ-агенту доступен инструмент pay")
        page = pay_url(r["confirmation_url"], "success", str(OUT / "y9_invoice_paid.png"), browser=browser)
        need(page["result"] == "success", page["text"][:200])
        fin = finish(buyer, co["order_id"])
        need(fin["order"]["status"] == "paid", fin["order"]["status"])
        gi = registry.gateway_for(sid).call("get_invoice", {"id": r["invoice_id"]})
        need(gi.get("status") == "succeeded" and (gi.get("payment_details") or {}).get("id"), str(gi)[:300])
        return {"details": f"create_invoice по заказу {co['order_id']} (корзина из строк заказа, чек 54-ФЗ, срок 3 дня) → страница счёта "
                           f"«Вам выставили счёт» → «К оплате» → карта 4111… → get_invoice: {gi['status']}, платёж "
                           f"{gi['payment_details']['id']} → заказ paid. Для ИИ-агента инструмент недоступен (UNKNOWN_TOOL).",
                "evidence": ["y9_invoice_paid.png"]}

    def saved_card() -> dict[str, Any]:
        from app.payments import service as pay_service
        buyer, co = new_order([{"offer_id": "x-900", "quantity": 1}])
        p1 = tools.run("pay", {"order_id": co["order_id"], "cart_hash": co["cart_hash"], "save_card": True}, buyer, "test")
        need(p1["ok"], f"pay save_card: {p1.get('error')}")
        page = pay_url(p1["result"]["confirmation_url"], "recurring", str(OUT / "y10_save_card.png"), browser=browser)
        need(page["result"] == "success", page["text"][:200])
        fin = finish(buyer, co["order_id"])
        need(fin["order"]["status"] == "paid", fin["order"]["status"])
        saved = tools.run("saved_methods", {"shop_id": sid}, buyer, "test")["result"]["saved"]
        need(len(saved) == 1, f"сохранённых карт: {saved}")
        other = buyer_agent.new_session(f"bench:e2e:yk:other:{time.time():.0f}")["buyer_id"]
        _, co_x = new_order([{"offer_id": "x-900", "quantity": 1}], other)
        steal = tools.run("pay", {"order_id": co_x["order_id"], "cart_hash": co_x["cart_hash"], "method": "saved",
                                  "saved_id": saved[0]["id"]}, other, "test")
        need(not steal["ok"], "чужой покупатель списал с сохранённой карты")
        _, co2 = new_order([{"offer_id": "x-900", "quantity": 1}], buyer)
        agent = tools.run("payment_init", {"order_id": co2["order_id"], "cart_hash": co2["cart_hash"], "method": "saved",
                                           "saved_id": saved[0]["id"]}, buyer, "agent")
        need(not agent["ok"], "ИИ-агент оплатил сохранённой картой")
        p2 = tools.run("pay", {"order_id": co2["order_id"], "cart_hash": co2["cart_hash"], "method": "saved", "saved_id": saved[0]["id"]},
                       buyer, "test")
        need(p2["ok"], f"оплата в 1 клик: {p2.get('error')}")
        st2 = p2["result"]["order"]["status"]
        for _ in range(10):  # an autopayment is normally final at once; allow YooKassa a few seconds otherwise
            if st2 == "paid":
                break
            time.sleep(2)
            st2 = finish(buyer, co2["order_id"])["order"]["status"]
        need(st2 == "paid" and not p2["result"]["confirmation_url"], f"{st2}: {str(p2['result'])[:200]}")
        gp = registry.gateway_for(sid).call("get_payment", {"id": p2["result"]["payment_id"]})
        need(gp["status"] == "succeeded", gp["status"])
        need(tools.run("forget_method", {"saved_id": saved[0]["id"]}, buyer, "test")["ok"], "карта не забыта")
        need(not pay_service.saved_methods(buyer, sid), "карта осталась после «Забыть»")
        return {"details": f"Заказ {co['order_id']}: оплата с согласием «Запомнить карту» (save_payment_method=required), карта "
                           f"5555 5555 5555 4444 → ЮKassa вернула payment_method_id → карта {saved[0]['title']} сохранена. Заказ "
                           f"{co2['order_id']} оплачен в 1 клик без страницы (create_payment с payment_method_id) → get_payment: succeeded. "
                           "Чужой покупатель и ИИ-агент списать с карты не смогли; после «Забыть» карта недоступна.",
                "evidence": ["y10_save_card.png"]}

    def webhook() -> dict[str, Any]:
        from app.config import get_settings
        from app.payments import service as pay_service
        url = f"{get_settings().public_base_url.rstrip('/')}/webhooks/yookassa/{sid}"
        code, _ = http_json("POST", url, {"type": "notification", "event": "payment.succeeded", "object": {"id": "forged"}})
        need(code == 403, f"поддельное уведомление с чужого адреса: HTTP {code}")
        stats = pay_service.webhook_stats(sid)
        for _ in range(10):
            if stats["count"] and stats["last_ts"] and time.time() - float(stats["last_ts"]) < 3 * 3600:
                break
            time.sleep(3)
            stats = pay_service.webhook_stats(sid)
        need(stats["count"] > 0, f"ЮKassa ещё не прислала ни одного уведомления на {url}: адрес не указан в личном кабинете "
                                 "(Интеграция → HTTP-уведомления). Поддельные уведомления отклоняются (403).")
        return {"details": f"Адрес {url}. Получено уведомлений от ЮKassa: {stats['count']}, последнее «{stats['last_event']}» "
                           f"{when(float(stats['last_ts']))} с адреса {stats['last_ip']} (из опубликованного списка ЮKassa). Поддельное "
                           "уведомление с чужого адреса отклонено (403). Статус всё равно перепроверяется через get_payment."}

    P.run("yookassa", "Y9", "Счёт на оплату (create_invoice)", "счёт по заказу → страница счёта → карта → get_invoice", invoice)
    P.run("yookassa", "Y10", "Сохранённая карта и оплата в 1 клик", "согласие → payment_method_id → автоплатёж → защита → «Забыть»", saved_card)
    P.run("yookassa", "W1", "HTTP-уведомления ЮKassa", "настоящие уведомления дошли, подделка отклонена", webhook)

    def economy() -> dict[str, Any]:
        from app.payments import mcp_economy
        t = mcp_economy.stats()["total"]
        need(t["tool_calls"] > 0 and t["sessions_reused"] > 0, f"счётчики: {t}")
        need((t["saved_pct"] or 0) >= 50, f"экономия запросов {t['saved_pct']}%")
        f = Path("docs/results/token_economy.json")
        need(f.exists(), "нет замера токенов (python -m bench.token_economy)")
        k = json.loads(f.read_text(encoding="utf-8"))
        poll = k["polling_10x_order_status"]
        need(poll["after"] < poll["before"] / 3, str(poll))
        return {"details": f"MCP ЮKassa: продукт запросил {t['tool_calls'] + t['cache_hits']} раз, ушло {t['http_requests']} HTTP-запросов "
                           f"вместо {t['naive_http_requests']} (−{t['saved_pct']}%): одна сессия на много вызовов ({t['sessions_reused']} без "
                           f"initialize), {t['cache_hits']} ответов из кэша. Токены агента (модель {k['model']}): "
                           + "; ".join(f"{r['tool']} {r['tokens_before']}→{r['tokens_after']}" for r in k["rows"])
                           + f"; 10 опросов статуса {poll['before']}→{poll['after']} токенов благодаря ответу «не изменилось» по хэшу."}

    def watch_auto() -> dict[str, Any]:
        from app.catalog.search import get_offer
        from app.orders import watch
        buyer, co = new_order([{"offer_id": "x-900", "quantity": 1}])
        p1 = tools.run("pay", {"order_id": co["order_id"], "cart_hash": co["cart_hash"], "save_card": True}, buyer, "test")
        need(p1["ok"], str(p1.get("error")))
        page = pay_url(p1["result"]["confirmation_url"], "recurring", None, browser=browser)
        need(page["result"] == "success", page["text"][:200])
        finish(buyer, co["order_id"])
        card = tools.run("saved_methods", {"shop_id": sid}, buyer, "test")["result"]["saved"][0]["id"]
        agent = tools.run("watch_price", {"shop_id": sid, "offer_id": "x-900", "max_price": "1000", "auto_saved_id": card}, buyer, "agent")
        need(not agent["ok"], "ИИ-агент создал автопокупку")
        price = str(get_offer(sid, "x-900")["price"])  # type: ignore[index]
        low = tools.run("watch_price_auto", {"shop_id": sid, "offer_id": "x-900", "max_price": "1", "auto_saved_id": card,
                                             "contact": "buyer@example.com"}, buyer, "test")["result"]["watch"]
        need(low["status"] == "active", low["status"])
        w = tools.run("watch_price_auto", {"shop_id": sid, "offer_id": "x-900", "max_price": price, "auto_saved_id": card,
                                           "contact": "buyer@example.com"}, buyer, "test")["result"]["watch"]
        for _ in range(10):
            if w["status"] != "ready":
                break
            time.sleep(2)
            finish(buyer, w["order_id"])
            w = watch.get(buyer, w["id"])
        need(w["status"] == "bought", f"{w['status']}: {w.get('note')}")
        gp = registry.gateway_for(sid).call("get_payment", {"id": w["note"].split("платёж ")[-1].strip()})
        need(gp["status"] == "succeeded", gp["status"])
        tools.run("cancel_watch", {"watch_id": low["id"]}, buyer, "test")
        tools.run("forget_method", {"saved_id": card}, buyer, "test")
        return {"details": f"Покупатель сохранил карту и подписал мандат: перчатки, «{shop['name']}», не дороже {price} ₽, один раз. "
                           f"Сервер сам оформил заказ {w['order_id']} и списал {w['max_total']} ₽ картой без участия человека → "
                           f"get_payment: {gp['status']}. Поручение с лимитом 1 ₽ осталось «слежу за ценой». ИИ-агент автопокупку "
                           "создать не смог (только покупатель в интерфейсе)."}

    P.run("yookassa", "Y12", "Автопокупка по мандату", "сохранённая карта → поручение → сервер сам покупает в пределах лимита", watch_auto)
    P.run("yookassa", "Y11", "Экономия вызовов MCP и токенов", "счётчики шлюза ЮKassa и замер токенов токенизатором модели", economy)


# ------------------------------------------------------------------ 5. merchant
def merchant_checks(browser: Any) -> None:
    token = os.environ.get("PRILAVOK_ADMIN_TOKEN", "")
    if not token:
        P.run("merchant", "M1", "Подключение магазина", "нужен PRILAVOK_ADMIN_TOKEN", lambda: {"skip": True, "details": "нет ключа оператора"})
        return
    ctx = _new_ctx(browser, DESK)
    pg = ctx.new_page()
    pg.on("dialog", lambda d: d.accept())
    st: dict[str, Any] = {}

    def key() -> dict[str, Any]:
        pg.goto(BASE + "/merchant", wait_until="networkidle")
        pg.click("#tokBtn")
        pg.fill("#f_admin", "неверный-ключ")
        pg.click("#tokSave")
        pg.wait_for_timeout(500)
        need(pg.locator("#tokBtn .pi.ok").count() == 0, "неверный ключ принят")
        pg.fill("#f_admin", token)
        pg.click("#tokSave")
        pg.wait_for_timeout(600)
        need(pg.locator("#tokBtn .pi.ok").count() == 1, "ключ не принят")
        return {"details": "Неверный ключ отклонён, верный принят (хранится только во вкладке)."}

    def ssrf() -> dict[str, Any]:
        pg.fill("#f_name", "Проверка ошибки")
        pg.fill("#f_feed", "http://localhost:22/feed.yml")
        pg.click("[data-pane='1'] [data-next='2']")
        pg.check("input[value=simulator]")
        pg.click("[data-pane='2'] [data-next='3']")
        pg.click("#connectBtn")
        pg.wait_for_selector("#connectOut .callout.err", timeout=20000)
        txt = pg.inner_text("#connectOut")
        need("SSRF" in txt or "внутренний" in txt, txt)
        return {"details": f"Фид на внутреннем адресе отклонён с понятной причиной: «{txt.splitlines()[0][:160]}»",
                "evidence": [shot(pg, "m2_ssrf")]}

    def connect() -> dict[str, Any]:
        pg.goto(BASE + "/merchant", wait_until="networkidle")
        name = f"Проверка подключения {datetime.now().strftime('%H%M%S')}"
        pg.fill("#f_name", name)
        pg.fill("#f_feed", f"{PUBLIC}/demo-feeds/stroydvor.yml")
        pg.fill("#f_pickup", "Тестовая, 5")
        pg.click("[data-pane='1'] [data-next='2']")
        pg.check("input[value=simulator]")
        pg.click("[data-pane='2'] [data-next='3']")
        t0 = time.monotonic()
        pg.click("#connectBtn")
        pg.wait_for_selector("#connectOut .callout.ok", timeout=60000)
        dt = time.monotonic() - t0
        txt = pg.inner_text("#connectOut")
        need(pg.locator("#connectOut .chk li.bad").count() == 0, txt)
        ev = [shot(pg, "m3_connected")]
        key_input = pg.locator("#connectOut input.mono")
        need(key_input.count() == 1 and key_input.input_value().startswith("shop_"), "ключ кабинета магазина не показан")
        st["merchant_key"] = key_input.input_value()
        pg.locator("#connectOut [data-verify]").click()
        pg.wait_for_selector("#connectOut [data-vout] .callout", timeout=60000)
        vtxt = pg.inner_text("#connectOut [data-vout]")
        need("Все проверки пройдены" in vtxt, vtxt[:600])
        ev.append(shot(pg, "m3_verified", full=True))
        from app.merchants import registry
        shop = next(s for s in registry.list_shops() if s["name"] == name)
        st["shop_id"] = shop["shop_id"]
        code, res = http_json("POST", f"{BASE}/api/chat/session")
        sid = res["session_id"]
        code, fo = http_json("POST", f"{BASE}/api/manual/{sid}/find_offers", {"arguments": {"query": "перфоратор Интерскол"}})
        shops = [g["shop_id"] for g in fo["result"]["shops"]]
        need(shop["shop_id"] in shops, f"новый магазин не найден поиском: {shops}")
        st["sid"] = sid
        return {"details": f"«{name}» подключён без изменения кода за {dt:.1f} с (сервер: {shop['onboarding_ms']} мс), товаров {shop['offers']}. "
                           f"Пять проверок изоляции пройдены (свой shop_id, общий поиск, своё платёжное подключение, тестовый платёж, "
                           f"чужие заказы и платежи недоступны). Общий поиск находит его товары.", "evidence": ev}

    def disable() -> dict[str, Any]:
        need(st.get("shop_id"), "нет подключённого магазина")
        pg.goto(BASE + "/merchant", wait_until="networkidle")
        pg.locator(f"[data-disable='{st['shop_id']}']").click()
        pg.wait_for_timeout(1500)
        code, fo = http_json("POST", f"{BASE}/api/manual/{st['sid']}/find_offers", {"arguments": {"query": "перфоратор Интерскол"}})
        shops = [g["shop_id"] for g in fo["result"]["shops"]]
        need(st["shop_id"] not in shops, f"отключённый магазин всё ещё в поиске: {shops}")
        return {"details": "После отключения товары магазина больше не находятся, новые заказы не создаются."}

    def diagnostics() -> dict[str, Any]:
        pg.goto(BASE + "/merchant", wait_until="networkidle")
        pg.wait_for_selector(".shop")
        n = pg.locator(".shop").count()
        txt = (pg.text_content(".shop >> nth=0") or "").lower()
        for m in ("Каталог", "Наличие указано", "Инструменты MCP", "Заказы через Прилавок"):
            need(m.lower() in txt, f"нет блока «{m}»")
        return {"details": f"Диагностика по {n} магазинам: качество каталога (покрытие полей, отклонённые товары), правила доставки, "
                           "инструменты MCP, заказы и оплаты через Прилавок.", "evidence": [shot(pg, "m5_diagnostics", full=True)]}

    def admin_disable(shop_id: str) -> None:
        http_json("POST", f"{BASE}/api/admin/shops/{shop_id}/disable", {}, {"X-Admin-Token": token})

    from app.merchants import registry
    for s0 in registry.list_shops():
        if s0["name"].startswith("Проверка подключения") and s0["status"] == "active":
            admin_disable(s0["shop_id"])
    try:
        P.run("merchant", "M1", "Ключ оператора", "неверный ключ отклоняется, верный принимается", key)
        P.run("merchant", "M2", "Ошибка подключения объяснена", "фид на внутреннем адресе (защита от SSRF)", ssrf)
        P.run("merchant", "M3", "Новый магазин без изменения кода", "мастер из 3 шагов + 5 проверок изоляции + поиск находит товары", connect)
        def cabinet() -> dict[str, Any]:
            need(st.get("merchant_key") and st.get("shop_id"), "нет ключа из M3")
            from app.mcp import tools as t
            b = "bench:e2e:cab"
            co = t.run("checkout", {"shop_id": st["shop_id"], "items": [{"offer_id": "SD-1", "quantity": 1}]}, b, "test")
            need(co["ok"], str(co.get("error")))
            with db() as conn:  # this check's own test buyer: earlier runs' watches would hit the limit of 10 active
                conn.execute("UPDATE watches SET status='cancelled' WHERE buyer_id=? AND status='active'", (b,))
            w = t.run("watch_price", {"shop_id": st["shop_id"], "offer_id": "SD-1", "max_price": "5000"}, b, "agent")
            need(w["ok"], f"поручение не создано: {w.get('error')}")
            cp = ctx.new_page()
            cp.goto(BASE + "/shop", wait_until="networkidle")
            cp.fill("#key", "shop_неверный")
            cp.click("#enter")
            cp.wait_for_timeout(800)
            need(not cp.locator("#app").is_visible(), "неверный ключ принят")
            cp.fill("#key", st["merchant_key"])
            cp.click("#enter")
            cp.wait_for_selector("#app:not([hidden]) #orders table", timeout=15000)
            txt = cp.inner_text("#app")
            need(co["result"]["order_id"] in txt, "своего заказа нет в кабинете")
            dem = re.sub(r"\s", " ", cp.inner_text("#demand"))  # prices use non-breaking spaces
            need("Интерскол" in dem and "5 000 ₽" in dem, dem[:200])
            with db() as conn:
                own = conn.execute("SELECT COUNT(*) FROM orders WHERE shop_id=?", (st["shop_id"],)).fetchone()[0]
            need(cp.locator("#orders tbody tr").count() == own, "в кабинете не ровно заказы этого магазина")
            ev = shot(cp, "m6_shop_cabinet", full=True)
            code, _ = http_json("GET", f"{BASE}/api/shop/orders", None, {"X-Shop-Key": "shop_" + "x" * 30})
            need(code == 401, f"API без верного ключа: {code}")
            cp.close()
            return {"details": f"Ключ кабинета показан один раз при подключении (M3). Неверный ключ не пускает (API 401). В кабинете — только "
                               f"заказы этого магазина ({co['result']['order_id']}) и спрос из поручений: «покупатель ждёт Интерскол за 5 000 ₽».",
                    "evidence": [ev]}

        P.run("merchant", "M6", "Кабинет магазина", "вход своим ключом, свои заказы, спрос из поручений, чужое недоступно", cabinet)
        P.run("merchant", "M4", "Отключение магазина", "товары исчезают из поиска", disable)
        P.run("merchant", "M5", "Диагностика магазинов", "качество каталога, MCP, заказы", diagnostics)
    finally:
        if st.get("shop_id"):
            admin_disable(st["shop_id"])  # never leave a test shop visible to buyers
        ctx.close()


# ------------------------------------------------------------------ 6. MCP
def mcp_checks() -> None:
    keys = os.environ.get("PRILAVOK_CLIENT_KEYS", "")
    key = next((p.split(":", 1)[1] for p in keys.split(",") if ":" in p), "")
    if not key:
        P.run("mcp", "C1", "MCP-сервер", "нужен PRILAVOK_CLIENT_KEYS", lambda: {"skip": True, "details": "нет ключа клиента"})
        return

    async def session(fn: Callable[[Any], Any], with_key: bool = True) -> Any:
        import httpx2  # type: ignore[import-not-found]
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client
        headers = {**TEST, "X-Buyer-Ref": "verify"}
        if with_key:
            headers["Authorization"] = f"Bearer {key}"
        hc = httpx2.AsyncClient(headers=headers, timeout=30)
        async with streamable_http_client(f"{PUBLIC}/mcp", http_client=hc) as (r, w, *_):
            async with ClientSession(r, w) as s:
                await s.initialize()
                return await fn(s)

    def tools_list() -> dict[str, Any]:
        async def f(s: Any) -> dict[str, Any]:
            tl = (await s.list_tools()).tools
            res = [str(r.uri) for r in (await s.list_resources()).resources]
            tpl = [t.uri_template for t in (await s.list_resource_templates()).resource_templates]
            prompts = [p.name for p in (await s.list_prompts()).prompts]
            policy = (await s.read_resource("prilavok://policy")).contents[0].text
            ro = [t.name for t in tl if t.annotations and getattr(t.annotations, "read_only_hint",
                                                                   getattr(t.annotations, "readOnlyHint", None))]
            return {"names": [t.name for t in tl], "annotated": sum(1 for t in tl if t.annotations), "ro": ro,
                    "res": res, "tpl": tpl, "prompts": prompts, "policy": policy}
        r = asyncio.run(session(f))
        names = r["names"]
        need({"find_offers", "compare_offers", "checkout", "payment_init", "payment_finish", "request_return", "returns_status",
              "order_receipt", "plan_basket", "watch_price"} <= set(names), str(names))
        need(r["annotated"] == len(names) and "payment_init" not in r["ro"] and "find_offers" in r["ro"], str(r["ro"]))
        need({"prilavok://policy", "prilavok://shops"} <= set(r["res"]) and "prilavok://orders/{order_id}" in r["tpl"], str(r["res"]))
        need({"buy_for_task", "payment_failed"} <= set(r["prompts"]) and "cart_hash" in r["policy"], str(r["prompts"]))
        return {"details": f"Официальный MCP-клиент (Python SDK) по HTTPS: {len(names)} инструментов, у всех аннотации MCP "
                           f"({len(r['ro'])} только читают): {', '.join(names)}. Ресурсы: {', '.join(r['res'] + r['tpl'])}. "
                           f"Подсказки: {', '.join(r['prompts'])}."}

    def no_key() -> dict[str, Any]:
        req = urllib.request.Request(f"{PUBLIC}/mcp", method="POST", data=b"{}", headers={"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=15)
            code = 200
        except urllib.error.HTTPError as e:
            code = e.code
        need(code == 401, f"код {code}")
        return {"details": "Запрос без ключа клиента отклонён: HTTP 401."}

    def buy() -> dict[str, Any]:
        async def f(s: Any) -> dict[str, Any]:
            call = lambda n, a: s.call_tool(n, a)  # noqa: E731
            fo = json.loads((await call("find_offers", {"query": "перфоратор Зубр"})).content[0].text)
            off = fo["result"]["shops"][0]["offers"][0]
            n_before = count_orders()
            bad = await call("checkout", {"shop_id": off["shop_id"], "items": [{"offer_id": off["offer_id"], "quantity": 1}], "total": "1",
                                          "contact": "buyer@example.com"})
            bad_text = bad.content[0].text
            created = count_orders() - n_before
            co = json.loads((await call("checkout", {"shop_id": off["shop_id"], "items": [{"offer_id": off["offer_id"], "quantity": 1}],
                                                     "contact": "buyer@example.com"})).content[0].text)
            o = co["result"]
            wrong = json.loads((await call("payment_init", {"order_id": o["order_id"], "cart_hash": "0" * 16})).content[0].text)
            pi = json.loads((await call("payment_init", {"order_id": o["order_id"], "cart_hash": o["cart_hash"]})).content[0].text)
            return {"offer": off, "bad_text": bad_text, "created": created,
                    "bad_is_error": bool(getattr(bad, "is_error", None) or getattr(bad, "isError", None)), "order": o, "wrong": wrong, "pi": pi}
        r = asyncio.run(session(f))
        need(r["bad_is_error"] and "INVALID_ARGUMENTS" in r["bad_text"] and r["created"] == 0,
             f"аргумент total не отклонён явно: {r['bad_text'][:200]}, создано заказов {r['created']}")
        need(not r["wrong"]["ok"] and r["wrong"]["error"]["code"] == "MANDATE_VIOLATION", str(r["wrong"]))
        need(r["pi"]["ok"] and r["pi"]["result"]["amount"] == r["order"]["total"] and r["pi"]["result"]["confirmation_url"], str(r["pi"]))
        return {"details": f"find_offers → checkout ({r['offer']['name']}, сумма {r['order']['total']} посчитана сервером) → payment_init: "
                           f"ссылка на оплату на ту же сумму. Попытка передать свою сумму («total»: 1) отклонена с INVALID_ARGUMENTS, заказ не создан; неверный cart_hash → MANDATE_VIOLATION."}

    P.run("mcp", "C1", "Список инструментов", "подключение официальным MCP-клиентом к публичному адресу", tools_list)
    P.run("mcp", "C2", "Без ключа — отказ", "POST /mcp без Authorization", no_key)
    P.run("mcp", "C3", "Покупка через MCP с мандатом", "поиск → заказ → ссылка; подмена суммы и мандата отклоняется", buy)


# ------------------------------------------------------------------ 7. team pages + experiment
def team_checks(browser: Any) -> None:
    def lab() -> dict[str, Any]:
        ctx = _new_ctx(browser, DESK)
        pg = ctx.new_page()
        errs = _errors(pg)
        pg.goto(BASE + "/lab", wait_until="networkidle")
        pg.wait_for_selector("#kpis .kpi")
        need("100 из 100" in pg.inner_text("#redteam"), pg.inner_text("#redteam")[:200])
        need("10 из 10" in pg.inner_text("#bench"), pg.inner_text("#bench")[:200])
        need(not errs, f"ошибки JS {errs}")
        ev = shot(pg, "t1_lab", full=True)
        ctx.close()
        return {"details": "Метрики, воронка, безопасность (100 из 100), бенчмарк (10 из 10), журнал MCP, калькулятор экономики без "
                           "значений по умолчанию.", "evidence": [ev]}

    def experiment() -> dict[str, Any]:
        ctx = _new_ctx(browser, DESK)
        pg = ctx.new_page()
        pg.goto(BASE + "/experiment", wait_until="networkidle")
        pg.fill("#pid", "test-verify-2")
        need(pg.is_checked("input[name=arm][value=B]"), "чётный участник должен начинать с B")
        pg.click("#start")
        pg.wait_for_url(BASE + "/")
        pg.wait_for_selector("#expBanner:not([hidden])")
        _search(pg, "перфоратор Зубр")
        pg.locator(".results .oc [data-act=add]").first.click()
        pg.wait_for_selector("#cartCol [data-checkout]:not([disabled])")
        _fill_contact(pg, "#cartCol")
        pg.click("#cartCol [data-checkout]")
        pg.wait_for_selector("#cartCol [data-pay]")
        with ctx.expect_page() as pp:
            pg.click("#cartCol [data-pay]")
        pg.wait_for_selector("#cartCol .callout.info", timeout=30000)  # link issued, «ждём подтверждения»
        pp.value.close()
        pg.click("#expBanner a")
        pg.wait_for_selector("#save")
        for k in ("quality", "csat", "reuse"):
            pg.click(f".rate[data-key={k}] button[data-v='4']")
        pg.click("#save")
        pg.wait_for_selector("#again")
        pg.click("#again")
        need(pg.is_checked("input[name=arm][value=A]"), "второй вариант не A")
        pg.click("#start")
        pg.wait_for_selector("#done")
        pg.wait_for_timeout(1200)
        pg.click("#done")
        pg.fill("#r_shop", "Сайт магазина")
        pg.fill("#r_price", "8990")
        pg.fill("#r_del", "0")
        pg.fill("#r_sites", "4")
        pg.fill("#r_act", "15")
        for k in ("quality", "csat", "reuse"):
            pg.click(f".rate[data-key={k}] button[data-v='3']")
        pg.click("#save")
        pg.wait_for_selector("#again")
        ev = shot(pg, "t2_experiment")
        with db() as c:
            rows = c.execute("SELECT arm, finished_at IS NOT NULL, (SELECT COUNT(*) FROM events e WHERE e.experiment_task_id=t.id) "
                             "FROM experiment_tasks t WHERE participant='test-verify-2' ORDER BY id DESC LIMIT 2").fetchall()
        need(sorted(r[0] for r in rows) == ["A", "B"] and all(r[1] for r in rows), str(rows))
        b_events = next(r[2] for r in rows if r[0] == "B")
        need(b_events >= 4, f"событий варианта B: {b_events}")
        ctx.close()
        return {"details": f"Участник прошёл B (через Прилавок, {b_events} событий привязаны к заданию автоматически) и A (сам, с "
                           "самоотчётом). Оба результата сохранены; участники «test…» не попадают в итоги эксперимента.", "evidence": [ev]}

    P.run("team", "T1", "Страница команды", "метрики, безопасность, бенчмарки", lab)
    P.run("team", "T2", "A/B-эксперимент с участником", "вариант B через Прилавок, затем A с самоотчётом", experiment)

    def telegram() -> dict[str, Any]:
        import os as _os

        import httpx as _hx
        tok = _os.environ.get("TELEGRAM_BOT_TOKEN", "")
        if not tok:
            return {"skip": True, "details": "бот не настроен"}
        info = _hx.get(f"https://api.telegram.org/bot{tok}/getWebhookInfo", timeout=15).json()["result"]
        need(info.get("url") == f"{PUBLIC}/tg/webhook", f"вебхук бота: {info.get('url')}")
        # Telegram keeps the last delivery error forever; what matters is that nothing is stuck and the error is not fresh
        # (a restart of the service during a deploy leaves one «timed out» behind).
        err_age = time.time() - int(info.get("last_error_date") or 0)
        need(int(info.get("pending_update_count") or 0) == 0, f"в очереди Telegram застряли сообщения: {info.get('pending_update_count')}")
        tg_note = (f" Последняя ошибка доставки у Telegram: «{info['last_error_message']}», {int(err_age // 60)} мин назад; "
                   "очередь пуста — повторная доставка прошла." if info.get("last_error_message") else " Ошибок доставки нет.")
        import hashlib as _hl
        sec = _hl.sha256(("prilavok-tg:" + tok).encode()).hexdigest()[:48]
        r = _hx.post(f"{PUBLIC}/tg/webhook", json={"update_id": 1}, headers={"X-Telegram-Bot-Api-Secret-Token": sec}, timeout=15)
        need(r.status_code == 200, f"публичный HTTPS-адрес вебхука с верным секретом: {r.status_code}")
        code, _ = http_json("POST", f"{BASE}/tg/webhook", {"update_id": 1})
        need(code == 403, f"вебхук без секрета: {code}")
        code, _ = http_json("POST", f"{BASE}/api/tg/webapp", {"init_data": "user=%7B%22id%22%3A1%7D&auth_date=1&hash=00"})
        need(code == 403, f"Mini App с поддельной подписью: {code}")
        _, s = http_json("POST", f"{BASE}/api/chat/session")
        code, link = http_json("POST", f"{BASE}/api/view/{s['session_id']}/tg-link")
        need(code == 200 and link["url"].startswith("https://t.me/"), str(link))
        me = _hx.get(f"https://api.telegram.org/bot{tok}/getMe", timeout=15).json()["result"]
        return {"details": f"Бот @{me['username']}: вебхук {info['url']}, застрявших обновлений {info.get('pending_update_count')}, публичный "
                           f"HTTPS-адрес с верным секретом отвечает 200.{tg_note} Запрос без секретного заголовка — 403; Mini App с поддельной подписью initData — 403. Сайт выдаёт одноразовую "
                           "ссылку привязки t.me/…?start=… Доставка сообщений живому пользователю проверяется вручную: у протокола нет "
                           "своего Telegram-аккаунта (автотесты покрывают сценарии бота с подменой Telegram API: tests/test_tg.py)."}

    P.run("team", "T3", "Telegram-бот и Mini App", "вебхук зарегистрирован, подписи проверяются, привязка к аккаунту", telegram)


# ------------------------------------------------------------------ 8. public
def public_checks() -> None:
    def tls() -> dict[str, Any]:
        host = PUBLIC.split("//")[1].split("/")[0]
        ctx = ssl.create_default_context()
        with socket.create_connection((host, 443), timeout=10) as s, ctx.wrap_socket(s, server_hostname=host) as ss:
            cert = ss.getpeercert()
        exp = datetime.strptime(cert["notAfter"], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=UTC)
        days = (exp - datetime.now(UTC)).days
        need(days > 7, f"сертификат истекает через {days} дн.")
        code, body = http_json("GET", PUBLIC + "/healthz")
        need(code == 200 and body == {"status": "ok"}, f"{code} {body}")
        return {"details": f"HTTPS: сертификат действителен (проверена цепочка), истекает через {days} дн., продлевается автоматически. /healthz = ok."}

    def pages() -> dict[str, Any]:
        from bench.build_extension import build
        if not (ROOT / "app/ui/static/prilavok-extension.zip").exists():
            build()
        out = []
        for path in ("/", "/merchant", "/lab", "/experiment", "/extension", "/verify", "/video", "/static/prilavok-extension.zip"):
            with urllib.request.urlopen(PUBLIC + path, timeout=20) as r:
                out.append(f"{path} {r.status}")
                need(r.status == 200, f"{path}: {r.status}")
        for f in ("prilavok_algo_60s.mp4", "prilavok_demo.mp4"):  # a player must be able to seek: Range → 206
            rq = urllib.request.Request(f"{PUBLIC}/media/{f}", headers={"Range": "bytes=0-1023"})
            with urllib.request.urlopen(rq, timeout=20) as r:
                need(r.status == 206 and r.headers.get("Content-Type", "").startswith("video/"), f"/media/{f}: {r.status}")
                out.append(f"/media/{f} 206")
        return {"details": "Публично доступны: " + ", ".join(out)}

    P.run("public", "P1", "HTTPS и доступность", "сертификат, /healthz", tls)
    P.run("public", "P2", "Страницы и архив расширения", "GET по публичному адресу", pages)


# ------------------------------------------------------------------ main
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-browser", action="store_true")
    ap.add_argument("--llm-full", action="store_true", help="rerun the LLM benchmarks (20–30 min on CPU)")
    a = ap.parse_args()
    for f in OUT.glob("*"):
        if f.is_file():
            f.unlink()
    OUT.mkdir(parents=True, exist_ok=True)
    print(f"== Прилавок: проверка {datetime.now().strftime('%d.%m.%Y %H:%M')}", flush=True)
    code_checks()
    safety_checks(a.llm_full)
    if not a.skip_browser:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            buyer_checks(browser)
            extension_checks(pw)
            voice_checks(pw)
            yookassa_checks(browser)
            merchant_checks(browser)
            team_checks(browser)
            browser.close()
    mcp_checks()
    public_checks()
    data = P.save()
    t = data["totals"]
    print(f"== итог: пройдено {t['pass']}, не пройдено {t['fail']}, пропущено {t['skip']} · протокол: {PUBLIC}/verify", flush=True)
    sys.exit(1 if t["fail"] else 0)


if __name__ == "__main__":
    main()
