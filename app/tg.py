"""Telegram: @counterru_bot — the same buyer as on the site, notifications that bring the buyer back, shopping in chat.

- Link: the site gives a one-time code → t.me/<bot>?start=<code> → the chat is tied to that buyer (orders, cards, поручения).
  /start without a code makes a new buyer for this chat.
- Mini App: the bot's menu button opens the site inside Telegram; initData is checked by HMAC (bot token) and the
  page gets this chat's session — no login, the same account.
- In chat: a text is a search (or a question to the AI helper in AI mode); buttons «Купить», «Следить за ценой»,
  «Сравнить»; checkout with a YooKassa payment link; /orders, /watches, /settings.
- Notifications: paid, payment failed, refund, a поручение fired (with «Оплатить»), one reminder about an unpaid order.
Money rules are the same as everywhere: the amount is fixed by the shop, the buyer pays on the YooKassa page.
Sending never blocks a payment: a single background worker, errors only go to the audit log.
"""
from __future__ import annotations

import hashlib
import hmac
import html
import json
import re
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import parse_qsl, quote

import httpx

from app.audit import logger as audit
from app.config import get_settings
from app.db import connect, now

API = "https://api.telegram.org/bot{token}/{method}"
_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tg")
REMIND_AFTER_S = 30 * 60
KB = {"keyboard": [[{"text": "🔎 Найти товар"}, {"text": "📦 Мои заказы"}], [{"text": "⏳ Поручения"}, {"text": "⚙️ Настройки"}]],
      "resize_keyboard": True, "is_persistent": True}
STATUS_ICON = {"paid": "✅", "payment_pending": "⏳", "created": "🧾", "payment_failed": "⚠️", "on_hold": "🛑",
               "price_changed": "🔁", "refunded": "↩️", "partially_refunded": "↩️", "cancelled": "✖️"}


def enabled() -> bool:
    return bool(get_settings().telegram_bot_token)


def secret() -> str:
    """Webhook secret for the X-Telegram-Bot-Api-Secret-Token header, derived from the bot token."""
    return hashlib.sha256(("prilavok-tg:" + get_settings().telegram_bot_token).encode()).hexdigest()[:48]


def call(method: str, **params: Any) -> dict[str, Any]:
    s = get_settings()
    try:
        r = httpx.post(API.format(token=s.telegram_bot_token, method=method), json=params, timeout=15)
        data: dict[str, Any] = r.json()
    except (httpx.HTTPError, ValueError) as e:
        data = {"ok": False, "description": f"{type(e).__name__}"}
    if not data.get("ok"):
        audit.log(kind="telegram", source="bot", status="error", tool=method, args={"chat_id": params.get("chat_id")},
                  result={"error": str(data.get("description"))[:200]}, duration_ms=0)
    return data


def send(chat_id: int, text: str, buttons: list[list[dict[str, Any]]] | None = None, keyboard: bool = False) -> dict[str, Any]:
    p: dict[str, Any] = {"chat_id": chat_id, "text": text[:4000], "parse_mode": "HTML", "disable_web_page_preview": True}
    if buttons:
        p["reply_markup"] = {"inline_keyboard": buttons}
    elif keyboard:
        p["reply_markup"] = KB
    return call("sendMessage", **p)


def send_photo(chat_id: int, mascot: str, caption: str, buttons: list[list[dict[str, Any]]] | None = None) -> dict[str, Any]:
    """Енот in the state of the event (the same character as on the site)."""
    p: dict[str, Any] = {"chat_id": chat_id, "photo": site(f"/static/mascot/{mascot}.jpg"), "caption": caption[:1000], "parse_mode": "HTML"}
    if buttons:
        p["reply_markup"] = {"inline_keyboard": buttons}
    r = call("sendPhoto", **p)
    return r if r.get("ok") else send(chat_id, caption, buttons)  # no photo (e.g. size limits) — the text still arrives


def e(s: Any) -> str:
    return html.escape(str(s if s is not None else ""))


def rub(v: Any) -> str:
    try:
        n = float(v)
    except (TypeError, ValueError):
        return "—"
    return f"{n:,.0f}".replace(",", " ") + " ₽" if n == int(n) else f"{n:,.2f}".replace(",", " ").replace(".", ",") + " ₽"


def site(path: str = "/") -> str:
    return get_settings().public_base_url.rstrip("/") + path


def webapp(path: str = "/") -> dict[str, Any]:
    return {"web_app": {"url": site(path)}}


# ---------------------------------------------------------------- storage
def user(chat_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM tg_users WHERE chat_id=?", (chat_id,)).fetchone()
    return dict(r) if r else None


def _bind(chat_id: int, buyer_id: str, session_id: str) -> dict[str, Any]:
    with connect() as conn:
        conn.execute("INSERT INTO tg_users(chat_id,buyer_id,session_id,ai_mode,notify,linked_at) VALUES (?,?,?,0,1,?) "
                     "ON CONFLICT(chat_id) DO UPDATE SET buyer_id=excluded.buyer_id, session_id=excluded.session_id,"
                     " linked_at=excluded.linked_at", (chat_id, buyer_id, session_id, now()))
    return user(chat_id) or {}


def ensure_user(chat_id: int) -> dict[str, Any]:
    u = user(chat_id)
    if u:
        return u
    from app.agents import buyer_agent
    s = buyer_agent.new_session(f"tg:{chat_id}")
    return _bind(chat_id, s["buyer_id"], s["session_id"])


def _set(chat_id: int, **kw: Any) -> None:
    cols = ", ".join(f"{k}=?" for k in kw)
    with connect() as conn:
        conn.execute(f"UPDATE tg_users SET {cols} WHERE chat_id=?", (*kw.values(), chat_id))  # noqa: S608 — our columns


def link_code(buyer_id: str, session_id: str) -> str:
    code = secrets.token_urlsafe(18)
    with connect() as conn:
        conn.execute("INSERT INTO tg_link_codes(code,buyer_id,session_id,expires_at) VALUES (?,?,?,?)",
                     (code, buyer_id, session_id, now() + 900))
    return code


def link_url(buyer_id: str, session_id: str) -> str:
    return f"https://t.me/{get_settings().telegram_bot_name}?start={link_code(buyer_id, session_id)}"


def linked_chats(buyer_id: str) -> list[int]:
    with connect() as conn:
        return [int(r[0]) for r in conn.execute("SELECT chat_id FROM tg_users WHERE buyer_id=? AND notify=1", (buyer_id,))]


def _cb(chat_id: int, data: dict[str, Any]) -> str:
    """Callback payloads live in the DB: Telegram allows only 64 bytes of callback_data."""
    with connect() as conn:
        cur = conn.execute("INSERT INTO tg_callbacks(chat_id,data,created_at) VALUES (?,?,?)",
                           (chat_id, json.dumps(data, ensure_ascii=False), now()))
    return f"c{cur.lastrowid}"


def _cb_get(chat_id: int, key: str) -> dict[str, Any] | None:
    if not key.startswith("c") or not key[1:].isdigit():
        return None
    with connect() as conn:
        r = conn.execute("SELECT data FROM tg_callbacks WHERE id=? AND chat_id=?", (int(key[1:]), chat_id)).fetchone()
    return json.loads(r[0]) if r else None


# ---------------------------------------------------------------- Mini App auth
def webapp_user(init_data: str, max_age_s: int = 86400) -> dict[str, Any] | None:
    """Validates Telegram WebApp initData (HMAC-SHA256 with the bot token). Returns the Telegram user or None."""
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    got = pairs.pop("hash", "")
    if not got:
        return None
    check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    key = hmac.new(b"WebAppData", get_settings().telegram_bot_token.encode(), hashlib.sha256).digest()
    want = hmac.new(key, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(want, got):
        return None
    if time.time() - int(pairs.get("auth_date", "0") or 0) > max_age_s:
        return None
    try:
        u = json.loads(pairs.get("user", "{}"))
    except ValueError:
        return None
    return u if isinstance(u, dict) and u.get("id") else None


def webapp_session(init_data: str) -> dict[str, Any] | None:
    u = webapp_user(init_data)
    if not u:
        return None
    rec = ensure_user(int(u["id"]))  # private chat id == user id
    return {"session_id": rec["session_id"], "buyer_id": rec["buyer_id"]}


# ---------------------------------------------------------------- notifications (called from payments / watches)
def notify(buyer_id: str, text: str, buttons: list[list[dict[str, Any]]] | None = None, mascot: str | None = None) -> None:
    if not enabled() or buyer_id.startswith(("bench:", "verify:", "rt:")):
        return
    chats = linked_chats(buyer_id)
    for chat in chats:
        if mascot:
            _pool.submit(send_photo, chat, mascot, text, buttons)
        else:
            _pool.submit(send, chat, text, buttons)


def order_event(new: str, order: dict[str, Any]) -> None:
    oid = order["order_id"]
    if new == "paid":
        notify(order["buyer_id"], f"✅ <b>Оплачено</b> · заказ {e(oid)} на {rub(order['total'])}\n"
               "Магазин получил заказ. Чек придёт на указанную почту или телефон.",
               [[{"text": "Открыть заказ", **webapp(f'/?order={quote(oid)}')}]], mascot="delivery")
    elif new == "payment_failed":
        notify(order["buyer_id"], f"⚠️ Оплата заказа {e(oid)} не прошла. Сумма зафиксирована — можно попробовать другой картой.",
               [[{"text": "Разобраться и оплатить", **webapp(f'/?order={quote(oid)}')}]])
    elif new == "on_hold":
        notify(order["buyer_id"], f"🛑 Заказ {e(oid)} на проверке у магазина. Повторно списывать не будем — магазин свяжется с вами.")


def refund_event(r: dict[str, Any]) -> None:
    text = {"succeeded": f"↩️ <b>Возврат {rub(r['amount'])}</b> по заказу {e(r['order_id'])}: деньги отправлены на карту.",
            "rejected": f"Магазин отказал в возврате по заказу {e(r['order_id'])}" + (f": {e(r.get('note'))}" if r.get("note") else "."),
            "canceled": f"ЮKassa отклонила возврат по заказу {e(r['order_id'])}."}.get(r["status"])
    if text:
        with connect() as conn:
            b = conn.execute("SELECT buyer_id FROM orders WHERE order_id=?", (r["order_id"],)).fetchone()
        if b:
            notify(b[0], text)


def watch_event(w: dict[str, Any]) -> None:
    name = w.get("name") or w.get("query") or "товар"
    if w["status"] == "bought":
        notify(w["buyer_id"], f"<b>Поручение выполнено</b>: «{e(name)}» куплен по вашему мандату.\n{e(w.get('note'))}",
               [[{"text": "Открыть заказ", **webapp(f"/?order={quote(w['order_id'])}")}]] if w.get("order_id") else None)
    elif w["status"] == "ready":
        btn = [[{"text": "💳 Оплатить", "callback_data": _cb_any(w["buyer_id"], {"a": "pay", "o": w["order_id"]})}],
               [{"text": "Открыть в Прилавке", **webapp(f"/?order={quote(w['order_id'])}")}]] if w.get("order_id") else None
        notify(w["buyer_id"], f"<b>Цена упала!</b> «{e(name)}»\n{e(w.get('note'))}\nСумма зафиксирована магазином.", btn, mascot="deal")
    elif w["status"] == "needs_action":
        notify(w["buyer_id"], f"Поручение «{e(name)}»: {e(w.get('note'))}",
               [[{"text": "Открыть Прилавок", **webapp('/')}]])


def _cb_any(buyer_id: str, data: dict[str, Any]) -> str:
    chats = linked_chats(buyer_id)
    return _cb(chats[0], data) if chats else "noop"


def remind_unpaid() -> int:
    """One reminder per order: created or waiting for payment for 30+ min, buyer linked to Telegram."""
    if not enabled():
        return 0
    with connect() as conn:
        rows = conn.execute(
            "SELECT o.order_id, o.buyer_id, o.total FROM orders o JOIN tg_users t ON t.buyer_id=o.buyer_id "
            "WHERE o.status IN ('created','payment_pending','payment_failed') AND o.created_at < ? AND o.created_at > ? "
            "AND o.order_id NOT IN (SELECT order_id FROM tg_reminders) GROUP BY o.order_id",
            (now() - REMIND_AFTER_S, now() - 2 * 86400)).fetchall()
        for r in rows:
            conn.execute("INSERT OR IGNORE INTO tg_reminders(order_id, sent_at) VALUES (?,?)", (r[0], now()))
    for oid, buyer, total in rows:
        notify(buyer, f"🧾 Заказ {e(oid)} на {rub(total)} ждёт оплаты. Сумма зафиксирована магазином; если передумали — просто не оплачивайте.",
               [[{"text": "💳 Оплатить", "callback_data": _cb_any(buyer, {"a": "pay", "o": oid})}]])
    return len(rows)


# ---------------------------------------------------------------- conversation
def handle_update(upd: dict[str, Any]) -> None:
    try:
        if "callback_query" in upd:
            _on_callback(upd["callback_query"])
        elif "message" in upd and upd["message"].get("chat", {}).get("type") == "private":
            (_support_message if support_mode() else _on_message)(upd["message"])
    except Exception as ex:  # noqa: BLE001 — one bad update must not break the bot
        audit.log(kind="telegram", source="bot", status="error", tool="update", args={},
                  result={"error": f"{type(ex).__name__}: {str(ex)[:200]}"}, duration_ms=0)


# ---------------------------------------------------------------- support mode
SUPPORT_ACK_EVERY_S = 10 * 60
SUPPORT_WELCOME = (
    "💬 <b>Помогите нам сделать «Прилавок» лучше!</b>\n"
    "Будем рады любой обратной связи о работе сервиса.\n\n"
    "<b>Что можно прислать:</b>\n"
    "🪲 Скриншот и описание ошибки в работе.\n"
    "💡 Идеи и предложения по улучшению.\n"
    "🛒 Пожелания по покупкам и оформлению заказов.\n"
    "✨ Любые другие мысли о том, как сделать сервис удобнее.\n\n"
    "Пишите свободно, нам важен каждый отзыв!\n"
    "<i>Команда «Прилавок 2.0»</i>")


def support_mode() -> bool:
    return get_settings().telegram_mode.strip().lower() == "support"


def support_chats() -> list[int]:
    return [int(x) for x in re.findall(r"-?\d+", get_settings().telegram_support_chats)]


def _support_remember(admin_chat: int, admin_msg: int | None, user_chat: int) -> None:
    if admin_msg:
        with connect() as conn:
            conn.execute("INSERT OR REPLACE INTO tg_support(admin_chat,admin_msg,user_chat,created_at) VALUES (?,?,?,?)",
                         (admin_chat, admin_msg, user_chat, now()))


def _support_user_of(admin_chat: int, admin_msg: int) -> int | None:
    with connect() as conn:
        r = conn.execute("SELECT user_chat FROM tg_support WHERE admin_chat=? AND admin_msg=?", (admin_chat, admin_msg)).fetchone()
    return int(r["user_chat"]) if r else None


def _support_message(m: dict[str, Any]) -> None:
    """Support-only bot: anything a person writes goes to the support chats; a reply there goes back to that person."""
    chat = int(m["chat"]["id"])
    text = (m.get("text") or "").strip()
    if chat in support_chats():
        return _support_answer(chat, m)
    if text.startswith("/start"):
        code = text[6:].strip()
        if code:  # a link from the site still ties the chat to the buyer: order notifications keep working
            _link(chat, code)
        send(chat, SUPPORT_WELCOME)
        return None
    if text.startswith("/"):
        send(chat, "Просто напишите свой вопрос — мы его получим и ответим здесь.")
        return None
    frm = m.get("from") or {}
    who = " ".join(x for x in (frm.get("first_name"), frm.get("last_name")) if x) or "без имени"
    uname = f"@{frm['username']}" if frm.get("username") else "нет username"
    head = f"<b>Новое обращение</b>\nОт: {e(who)} ({e(uname)}), id <code>{chat}</code>\nЧтобы ответить, сделайте reply на это сообщение."
    delivered = 0
    for admin in support_chats():
        h = send(admin, head)
        _support_remember(admin, (h.get("result") or {}).get("message_id"), chat)
        c = call("copyMessage", chat_id=admin, from_chat_id=chat, message_id=m["message_id"])
        _support_remember(admin, (c.get("result") or {}).get("message_id"), chat)
        delivered += bool(c.get("ok"))
    audit.log(kind="telegram", source="support", status="ok" if delivered else "error", tool="support_in",
              args={"from": chat}, result={"delivered": delivered}, duration_ms=0)
    if not delivered:
        send(chat, "Не получилось передать сообщение, попробуйте ещё раз чуть позже.")
        return None
    if not _support_acked_recently(chat):
        send(chat, "Спасибо! Сообщение передано команде, ответим здесь.")
        _support_ack(chat)
    return None


def _support_ack(chat: int) -> None:
    with connect() as conn:
        conn.execute("INSERT INTO tg_support(admin_chat,admin_msg,user_chat,created_at) VALUES (0,?,?,?) "
                     "ON CONFLICT(admin_chat,admin_msg) DO UPDATE SET created_at=excluded.created_at", (chat, chat, time.time()))


def _support_acked_recently(chat: int) -> bool:
    with connect() as conn:
        r = conn.execute("SELECT created_at FROM tg_support WHERE admin_chat=0 AND admin_msg=?", (chat,)).fetchone()
    return bool(r) and time.time() - float(r["created_at"]) < SUPPORT_ACK_EVERY_S


def _support_answer(admin: int, m: dict[str, Any]) -> None:
    reply = m.get("reply_to_message") or {}
    target = _support_user_of(admin, int(reply["message_id"])) if reply.get("message_id") else None
    if not target:
        if (m.get("text") or "").startswith("/start"):
            send(admin, "Вы в списке поддержки: сюда приходят обращения пользователей бота. "
                 "Чтобы ответить, сделайте reply на обращение.")
        else:
            send(admin, "Чтобы ответить пользователю, сделайте reply на его обращение.")
        return None
    if m.get("text"):
        r = send(target, "<b>Ответ поддержки:</b>\n" + e(m["text"]))
    else:
        send(target, "<b>Ответ поддержки:</b>")
        r = call("copyMessage", chat_id=target, from_chat_id=admin, message_id=m["message_id"])
    ok = bool(r.get("ok"))
    send(admin, "Отправлено." if ok else "Не доставлено: пользователь мог заблокировать бота.")
    for other in support_chats():  # the other support person sees that it is answered
        if other != admin and ok:
            frm = m.get("from") or {}
            send(other, f"{e(frm.get('first_name') or 'Коллега')} ответил(а) пользователю id <code>{target}</code>:\n"
                 + e(m.get("text") or "[вложение]"))
    audit.log(kind="telegram", source="support", status="ok" if ok else "error", tool="support_out",
              args={"to": target}, result={}, duration_ms=0)
    return None


def _tool(u: dict[str, Any], name: str, **args: Any) -> dict[str, Any]:
    from app.mcp import tools
    return tools.run(name, args, u["buyer_id"], "ui")


def _on_message(m: dict[str, Any]) -> None:
    chat = int(m["chat"]["id"])
    text = (m.get("text") or "").strip()
    if text.startswith("/start"):
        return _start(chat, text[6:].strip())
    u = ensure_user(chat)
    if u.get("pending") == "contact" and text and not text.startswith("/"):
        _set(chat, contact=text[:254], pending=None)
        pend = json.loads(u.get("pending_data") or "{}")
        send(chat, "Спасибо, сохранил для чеков.")
        if pend.get("a") == "buy":
            return _buy(chat, ensure_user(chat), pend)
        return None
    if u.get("pending") == "watch_price" and text and not text.startswith("/"):
        pend = json.loads(u.get("pending_data") or "{}")
        price = re.sub(r"[^\d]", "", text)
        _set(chat, pending=None)
        if price:
            return _watch(chat, u, pend, price)
    if text in ("/orders", "📦 Мои заказы"):
        return _orders(chat, u)
    if text in ("/watches", "⏳ Поручения"):
        return _watches(chat, u)
    if text in ("/settings", "⚙️ Настройки"):
        return _settings(chat, u)
    if text in ("/help", "🔎 Найти товар"):
        send(chat, "Напишите, что ищете, например: <i>перфоратор для бетона до 10 000</i> или <i>бур 8 мм</i>.\n"
             "Я поищу во всех магазинах Прилавка, покажу итог с получением, а оплата — на странице ЮKassa магазина.", keyboard=True)
        return None
    if text.startswith("/"):
        send(chat, "Не знаю такой команды. Есть /orders, /watches, /settings.", keyboard=True)
        return None
    if text:
        _set(chat, last_query=text[:300])
        return _ask(chat, u, text) if u.get("ai_mode") else _search(chat, u, text)
    return None


def _link(chat: int, code: str) -> bool:
    with connect() as conn:
        r = conn.execute("SELECT * FROM tg_link_codes WHERE code=? AND expires_at>? AND used_at IS NULL", (code, now())).fetchone()
        if r:
            conn.execute("UPDATE tg_link_codes SET used_at=? WHERE code=?", (now(), code))
    if r:
        _bind(chat, r["buyer_id"], r["session_id"])
    return bool(r)


def _start(chat: int, code: str) -> None:
    linked = _link(chat, code) if code else False
    ensure_user(chat)
    call("setChatMenuButton", chat_id=chat, menu_button={"type": "web_app", "text": "Прилавок", "web_app": {"url": site("/?from=tg")}})
    head = ("<b>Готово — Telegram подключён к вашему Прилавку.</b>\nСюда придут: оплата, возвраты и сработавшие поручения «купи, когда подешевеет»."
            if linked else "<b>Привет! Я Енот из Прилавка.</b>\nИщу товар сразу во всех подключённых магазинах, сравниваю итог с доставкой "
            "и характеристики, слежу за ценой. Оплата — на защищённой странице ЮKassa магазина, сумму фиксирует магазин.")
    send_photo(chat, "idle", head)
    send(chat, "Напишите, что ищете — например, <i>наушники с шумоподавлением</i> или "
         "<i>собери для дачи: триммер, шланг и колонку</i>.", keyboard=True)
    send(chat, "Каталог, корзина и заказы — в приложении:", [[{"text": "🛍 Открыть Прилавок", **webapp('/?from=tg')}]])


def _offers_from(result: dict[str, Any]) -> list[dict[str, Any]]:
    out = [o | {"shop_name": o.get("shop_name") or g.get("shop_name")} for g in result.get("shops", []) for o in g["offers"]]
    return sorted(out, key=lambda o: (o.get("relevance_rank") or 99))


def _offer_buttons(chat: int, offers: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    rows = []
    for o in offers[:4]:
        if not str(o.get("availability", "")).startswith("нет"):
            rows.append([{"text": f"🛒 {o['name'][:28]} · {rub(o['price'])}", "callback_data": _cb(chat, {"a": "buy", "s": o["shop_id"], "o": o["offer_id"]})},
                         {"text": "⏳", "callback_data": _cb(chat, {"a": "watchask", "s": o["shop_id"], "o": o["offer_id"], "p": str(o["price"]), "n": o["name"][:60]})}])
    if len({o["shop_id"] for o in offers[:4]}) > 1:
        rows.append([{"text": "⚖️ Сравнить цену и характеристики", "callback_data": _cb(chat, {"a": "cmp", "i": [[o["shop_id"], o["offer_id"]] for o in offers[:4]]})}])
    rows.append([{"text": "🤖 Спросить помощника", "callback_data": _cb(chat, {"a": "ai"})}])
    return rows


def _offer_line(o: dict[str, Any]) -> str:
    tot = o.get("total_with_cheapest_fulfillment")
    how = "самовывоз" if o.get("cheapest_fulfillment") == "pickup" else "доставка"
    old = f" <s>{rub(o['oldprice'])}</s>" if o.get("oldprice") else ""
    return (f"• <b>{e(o['name'])}</b>\n  {rub(o['price'])}{old} · {e(o['shop_name'])} · {e(str(o.get('availability', '')).replace(' (по данным фида)', ''))}"
            + (f"\n  итого {rub(tot)} ({how})" if tot else ""))


def _search(chat: int, u: dict[str, Any], text: str) -> None:
    call("sendChatAction", chat_id=chat, action="typing")
    m = re.search(r"до\s*(\d[\d\s]{2,8})", text)
    args: dict[str, Any] = {"query": re.sub(r"до\s*\d[\d\s]*\s*(₽|руб\w*|р\.?)?", "", text).strip() or text, "limit_per_shop": 4}
    if m:
        args["max_price"] = float(re.sub(r"\s", "", m.group(1)))
    r = _tool(u, "find_offers", **args)
    offers = _offers_from(r["result"]) if r.get("ok") else []
    if not offers:
        send(chat, "Ничего не нашёл в подключённых магазинах. Попробуйте проще: «перфоратор», «бур 8 мм». "
             "Сравниваю только магазины Прилавка, не весь рынок.")
        return
    best = min((o for o in offers if o.get("total_with_cheapest_fulfillment") and not str(o.get("availability", "")).startswith("нет")),
               key=lambda o: float(o["total_with_cheapest_fulfillment"]), default=None)
    head = f"Нашёл {len(offers)} в {len({o['shop_id'] for o in offers})} магазинах" + (f" до {rub(args['max_price'])}" if m else "") + "."
    if best:
        head += f"\nВыгоднее всего с получением — <b>{e(best['name'])}</b> в «{e(best['shop_name'])}»: {rub(best['total_with_cheapest_fulfillment'])}."
    send(chat, head + "\n\n" + "\n".join(_offer_line(o) for o in offers[:5]), _offer_buttons(chat, offers))


def _ask(chat: int, u: dict[str, Any], text: str) -> None:
    from app.agents import buyer_agent
    call("sendChatAction", chat_id=chat, action="typing")
    send(chat, "Думаю… (ИИ-помощник на нашем сервере, 15–20 секунд)")
    evs = buyer_agent.chat(u["session_id"], text)
    final = next((x["text"] for x in reversed(evs) if x["type"] == "assistant"), None)
    err = next((x["text"] for x in evs if x["type"] == "error"), None)
    offers: list[dict[str, Any]] = []
    for x in evs:
        if x["type"] == "tool" and x["name"] == "find_offers" and x["ok"]:
            offers = _offers_from(x["result"])
        if x["type"] == "tool" and x["name"] == "payment_init" and x["ok"] and x["result"].get("confirmation_url"):
            send(chat, f"Ссылка на оплату {rub(x['result']['amount'])}:", [[{"text": "💳 Оплатить на странице ЮKassa", "url": x["result"]["confirmation_url"]}]])
    send(chat, e(final or err or "Не получилось ответить, попробуйте ещё раз."), _offer_buttons(chat, offers) if offers else None)


def _orders(chat: int, u: dict[str, Any]) -> None:
    from app.orders.checkout import order_view
    with connect() as conn:
        ids = [r[0] for r in conn.execute("SELECT order_id FROM orders WHERE buyer_id=? ORDER BY created_at DESC LIMIT 5", (u["buyer_id"],))]
    if not ids:
        send(chat, "Заказов пока нет. Напишите, что ищете.")
        return
    for oid in ids:
        o = order_view(oid, u["buyer_id"])
        btn = []
        if o["status"] in ("created", "payment_failed", "payment_pending"):
            btn.append([{"text": "💳 Оплатить", "callback_data": _cb(chat, {"a": "pay", "o": oid})}])
        btn.append([{"text": "Открыть", **webapp(f"/?order={quote(oid)}")}])
        send(chat, f"{STATUS_ICON.get(o['status'], '•')} <b>{e(oid)}</b> · {e(o['shop_name'])} · {rub(o['total'])}\n"
             f"{e(', '.join(i['name'] for i in o['items'])[:200])}\n<i>{e(o['status_text'])}</i>", btn)


def _watches(chat: int, u: dict[str, Any]) -> None:
    from app.orders import watch
    ws = watch.list_for(u["buyer_id"])[:6]
    if not ws:
        send(chat, "Поручений нет. Под найденным товаром нажмите ⏳ — я сообщу, когда он подешевеет.")
        return
    for w in ws:
        btn = [[{"text": "Отменить", "callback_data": _cb(chat, {"a": "wcancel", "w": w["id"]})}]] if w["status"] == "active" else None
        send(chat, f"⏳ <b>{e(w.get('name') or w.get('query'))}</b>\nне дороже {rub(w['max_price'])} · {e(w['status_text'])}"
             + (" · автопокупка" if w["auto"] else "") + (f"\n{e(w['note'])}" if w.get("note") else ""), btn)


def _settings(chat: int, u: dict[str, Any]) -> None:
    send(chat, "<b>Настройки</b>\n"
         f"Режим ответов: {'🤖 ИИ-помощник (15–20 с, рассуждает)' if u.get('ai_mode') else '⚡ быстрый поиск (1 с)'}\n"
         f"Уведомления: {'включены' if u.get('notify') else 'выключены'}\n"
         f"Почта/телефон для чеков: {e(u.get('contact')) if u.get('contact') else 'не указаны'}",
         [[{"text": "Переключить режим ответов", "callback_data": _cb(chat, {"a": "mode"})}],
          [{"text": "Уведомления вкл/выкл", "callback_data": _cb(chat, {"a": "notify"})}],
          [{"text": "Отвязать Telegram", "callback_data": _cb(chat, {"a": "unlink"})}]])


def _buy(chat: int, u: dict[str, Any], d: dict[str, Any]) -> None:
    from app.merchants import registry
    shop = registry.get_shop(d["s"])
    if (shop.get("receipt") or {}).get("enabled") and not u.get("contact"):
        _set(chat, pending="contact", pending_data=json.dumps(d))
        send(chat, "Магазин пришлёт чек (54-ФЗ). Напишите почту или телефон для чека — сохраню для следующих покупок.")
        return
    co = _tool(u, "checkout", shop_id=d["s"], items=[{"offer_id": d["o"], "quantity": 1}], fulfillment="pickup",
               **({"contact": u["contact"]} if u.get("contact") else {}))
    if not co["ok"]:
        send(chat, f"Не получилось оформить: {e(co['error']['message'])}")
        return
    o = co["result"]
    pi = _tool(u, "payment_init", order_id=o["order_id"], cart_hash=o["cart_hash"])
    if not pi["ok"]:
        send(chat, f"Заказ {e(o['order_id'])} оформлен, но ссылка не создалась: {e(pi['error']['message'])}")
        return
    sim = "СИМУЛЯТОР" in str(o.get("payment_gateway", "")).upper()
    send(chat, f"🧾 <b>Заказ {e(o['order_id'])}</b> · {e(o['shop_name'])}\n{e(o['items'][0]['name'])} — самовывоз"
         + (f": {e((o.get('fulfillment') or {}).get('pickup', {}).get('address'))}" if (o.get("fulfillment") or {}).get("pickup") else "")
         + f"\n🔒 Сумма зафиксирована магазином: <b>{rub(o['total'])}</b>\n"
         + ("Демо-магазин: откроется симулятор оплаты, деньги не списываются." if sim else "Оплата — на защищённой странице ЮKassa магазина."),
         [[{"text": f"💳 Оплатить {rub(o['total'])}", "url": pi["result"]["confirmation_url"]}],
          [{"text": "Проверить оплату", "callback_data": _cb(chat, {"a": "check", "o": o["order_id"]})}]])


def _watch(chat: int, u: dict[str, Any], d: dict[str, Any], price: str) -> None:
    r = _tool(u, "watch_price", shop_id=d["s"], offer_id=d["o"], max_price=price, **({"contact": u["contact"]} if u.get("contact") else {}))
    if not r["ok"]:
        send(chat, f"Не получилось: {e(r['error']['message'])}")
        return
    w = r["result"]["watch"]
    send(chat, f"⏳ Слежу: «{e(d.get('n'))}» не дороже {rub(price)}. Проверяю цены сам и напишу сюда, как только подойдёт — "
         "заказ будет готов, останется оплатить." if w["status"] == "active" else f"Цена уже подходит: {e(w['status_text'])}")


def _on_callback(q: dict[str, Any]) -> None:
    chat = int(q["message"]["chat"]["id"])
    call("answerCallbackQuery", callback_query_id=q["id"])
    u = ensure_user(chat)
    d = _cb_get(chat, q.get("data", ""))
    if not d:
        return
    a = d["a"]
    if a == "buy":
        _buy(chat, u, d)
    elif a == "watchask":
        p = float(d["p"])
        _set(chat, pending="watch_price", pending_data=json.dumps(d))
        send(chat, f"До какой цены ждать «{e(d['n'])}»? Сейчас {rub(p)}. Напишите число или выберите:",
             [[{"text": f"−5% · {rub(int(p * 0.95))}", "callback_data": _cb(chat, d | {"a": "watch", "v": str(int(p * 0.95))})},
               {"text": f"−10% · {rub(int(p * 0.9))}", "callback_data": _cb(chat, d | {"a": "watch", "v": str(int(p * 0.9))})}]])
    elif a == "watch":
        _set(chat, pending=None)
        _watch(chat, u, d, d["v"])
    elif a == "cmp":
        r = _tool(u, "compare_offers", items=[{"shop_id": s, "offer_id": o} for s, o in d["i"]])
        if not r["ok"]:
            send(chat, e(r["error"]["message"]))
            return
        c = r["result"]
        best = next(o for o in c["offers"] if o["offer_id"] == c["best"]["offer_id"] and o["shop_id"] == c["best"]["shop_id"])
        lines = [f"⚖️ <b>Сравнение</b>\nДешевле с получением — <b>{e(best['name'])}</b> в «{e(best['shop_name'])}»: {rub(c['best']['total'])}."]
        v = (c.get("specs") or {}).get("verdict")
        if v:
            lines.append("💪 " + e(v["text"]))
        for row in (c.get("specs") or {}).get("rows", [])[:5]:
            vals = " | ".join(("✓ " if i in row["best"] else "") + e(x if x is not None else "—") for i, x in enumerate(row["values"]))
            lines.append(f"• {e(row['key'])}: {vals}")
        send(chat, "\n".join(lines))
    elif a == "ai":
        q_text = u.get("last_query")
        if q_text:
            _ask(chat, u, q_text)
    elif a == "pay":
        from app.orders.checkout import order_view
        o = order_view(d["o"], u["buyer_id"])
        pi = _tool(u, "payment_init", order_id=o["order_id"], cart_hash=o["cart_hash"])
        if pi["ok"] and pi["result"].get("confirmation_url"):
            send(chat, f"Заказ {e(o['order_id'])}: {rub(o['total'])}, сумма зафиксирована.",
                 [[{"text": "💳 Оплатить на странице ЮKassa", "url": pi["result"]["confirmation_url"]}],
                  [{"text": "Проверить оплату", "callback_data": _cb(chat, {"a": "check", "o": o["order_id"]})}]])
        else:
            send(chat, e(pi.get("error", {}).get("message") or "Заказ уже оплачен."))
    elif a == "check":
        r = _tool(u, "payment_finish", order_id=d["o"])
        st = (r.get("result") or {}).get("order", {}).get("status_text") if r.get("ok") else r["error"]["message"]
        send(chat, f"Заказ {e(d['o'])}: {e(st)}")
    elif a == "wcancel":
        r = _tool(u, "cancel_watch", watch_id=d["w"])
        send(chat, "Поручение отменено." if r["ok"] else e(r["error"]["message"]))
    elif a == "mode":
        _set(chat, ai_mode=0 if u.get("ai_mode") else 1)
        _settings(chat, ensure_user(chat))
    elif a == "notify":
        _set(chat, notify=0 if u.get("notify") else 1)
        _settings(chat, ensure_user(chat))
    elif a == "unlink":
        with connect() as conn:
            conn.execute("DELETE FROM tg_users WHERE chat_id=?", (chat,))
        send(chat, "Telegram отвязан: уведомления больше не придут. /start — начать заново.")


def setup() -> dict[str, Any]:
    """Register the webhook, commands and the menu button (idempotent)."""
    hook = call("setWebhook", url=site("/tg/webhook"), secret_token=secret(), allowed_updates=["message", "callback_query"],
                drop_pending_updates=True)
    if support_mode():
        call("setMyCommands", commands=[{"command": "start", "description": "Написать в поддержку"}])
        call("setChatMenuButton", menu_button={"type": "commands"})
        call("setMyDescription", description="Обратная связь «Прилавка»: ошибки со скриншотами, идеи, пожелания по покупкам. Пишите свободно, мы ответим в этом чате.")
        call("setMyShortDescription", short_description="Поддержка Прилавка: вопросы и обращения.")
        return {"webhook": hook.get("ok"), "url": site("/tg/webhook"), "mode": "support", "support_chats": len(support_chats())}
    call("setMyCommands", commands=[{"command": "orders", "description": "Мои заказы"},
                                    {"command": "watches", "description": "Поручения «купи, когда подешевеет»"},
                                    {"command": "settings", "description": "Режим ответов и уведомления"},
                                    {"command": "help", "description": "Как искать"}])
    call("setChatMenuButton", menu_button={"type": "web_app", "text": "Прилавок", "web_app": {"url": site("/?from=tg")}})
    call("setMyDescription", description="Енот из Прилавка: ищет товар во всех подключённых магазинах, сравнивает итог с доставкой "
         "и характеристики, следит за ценой. Оплата — на странице ЮKassa магазина.")
    return {"webhook": hook.get("ok"), "url": site("/tg/webhook")}
