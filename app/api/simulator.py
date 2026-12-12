"""SIMULATOR payment page for demo shops without a YooKassa token. Clearly labelled as not YooKassa."""
from __future__ import annotations

from html import escape

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse

from app import db

router = APIRouter(prefix="/sim", include_in_schema=False)

SIM_OUTCOMES = [("success", "Оплатить успешно"), ("insufficient_funds", "Отказ: недостаточно средств"),
                ("3d_secure_failed", "Отказ: 3-D Secure не пройден"), ("card_expired", "Отказ: карта просрочена"),
                ("fraud_suspected", "Отказ: подозрение на мошенничество")]


def _render(pid: str) -> str:
    with db.connect() as conn:
        r = conn.execute("SELECT * FROM sim_payments WHERE payment_id=?", (pid,)).fetchone()
    if r is None:
        raise HTTPException(404)
    if r["status"] == "pending":
        body = "".join(f'<button name="outcome" value="{v}" class="{"ok" if v == "success" else "bad"}">{t}</button>'
                       for v, t in SIM_OUTCOMES)
        body = f'<form method="post">{body}</form>'
    else:
        back = ('<a href="/shop">Вернуться в кабинет магазина</a>' if pid.startswith("bill-")
                else "Вернитесь в чат и напишите «оплатил».")
        body = f'<p class="done">Платёж уже в статусе <b>{escape(r["status"])}</b>. {back}</p>'
    amount = f"{float(r['amount']):,.2f}".replace(",", " ")
    # the description comes from the shop's feed (product names): untrusted text, always escaped
    return f"""<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<script src="/static/i18n.js?v=10"></script><title>СИМУЛЯТОР оплаты</title><link rel="stylesheet" href="/static/sim.css">
<body><div class="banner">СИМУЛЯТОР — это не ЮKassa и не настоящая оплата. Режим для демо без MCP-токена.</div>
<main><p class="k">Платёж</p><h1>{amount} {escape(r["currency"])}</h1>
<p class="desc">{escape(r["description"])}</p>{body}</main></body></html>"""


@router.get("/checkout/{pid}", response_class=HTMLResponse)
async def sim_page(pid: str) -> str:
    return await run_in_threadpool(_render, pid)


@router.post("/checkout/{pid}", response_class=HTMLResponse)
async def sim_submit(pid: str, request: Request) -> str:
    from app.payments import gateway, service
    form = await request.form()
    outcome = str(form.get("outcome", ""))
    if outcome not in {o for o, _ in SIM_OUTCOMES}:
        raise HTTPException(400)
    await run_in_threadpool(gateway.sim_complete, pid, outcome)

    def _notify() -> None:
        # Simulated webhook, same path as a real YooKassa notification: the body is not
        # trusted, handle_webhook re-reads the status through the shop gateway.
        with db.connect() as conn:
            r = conn.execute("SELECT shop_id FROM payment_attempts WHERE payment_id=?", (pid,)).fetchone()
        if r:
            event = "payment.succeeded" if outcome == "success" else "payment.canceled"
            service.handle_webhook(r[0], {"event": event, "object": {"id": pid}}, "simulator")
    await run_in_threadpool(_notify)
    return await run_in_threadpool(_render, pid)
