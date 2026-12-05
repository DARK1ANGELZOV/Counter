"""Telegram bot: same buyer as on the site, notifications only to linked chats, Mini App auth by HMAC."""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any
from urllib.parse import urlencode

import pytest

from app import tg
from app.mcp import tools

TOKEN = "123:TEST"


class Sync:
    def submit(self, fn: Any, *a: Any) -> None:
        fn(*a)


@pytest.fixture
def bot(env: Any, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    from app.config import get_settings
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    get_settings.cache_clear()
    sent: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(tg, "call", lambda method, **p: sent.append((method, p)) or {"ok": True, "result": {}})
    monkeypatch.setattr(tg, "_pool", Sync())
    return sent


def msgs(sent: list[tuple[str, dict[str, Any]]], chat: int) -> list[dict[str, Any]]:
    """Text messages and photos (Енот) with captions, as the user sees them."""
    return [p | {"text": p.get("text") or p.get("caption", "")} for m, p in sent
            if m in ("sendMessage", "sendPhoto") and p["chat_id"] == chat]


def init_data(user_id: int, age: int = 0, token: str = TOKEN) -> str:
    fields = {"auth_date": str(int(time.time()) - age), "user": json.dumps({"id": user_id, "first_name": "A"})}
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    key = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    return urlencode(fields | {"hash": hmac.new(key, check.encode(), hashlib.sha256).hexdigest()})


def test_mini_app_signature(bot: Any) -> None:
    assert tg.webapp_user(init_data(42))["id"] == 42
    assert tg.webapp_user(init_data(42, token="999:OTHER")) is None       # signed by another bot
    assert tg.webapp_user(init_data(42, age=3 * 86400)) is None             # too old
    assert tg.webapp_user(init_data(42).replace("first_name", "first_nam")) is None  # tampered
    s1 = tg.webapp_session(init_data(42))
    assert s1 and tg.webapp_session(init_data(42))["session_id"] == s1["session_id"]  # the same account every time


def test_site_link_binds_chat_to_the_same_buyer_and_notifies(bot: Any, env: Any) -> None:
    from app.agents import buyer_agent
    sess = buyer_agent.new_session("web:site-buyer")
    url = tg.link_url(sess["buyer_id"], sess["session_id"])
    code = url.split("start=")[1]
    tg.handle_update({"message": {"chat": {"id": 7, "type": "private"}, "text": f"/start {code}"}})
    assert tg.user(7)["buyer_id"] == "web:site-buyer"
    assert "подключён" in msgs(bot, 7)[0]["text"]
    tg.handle_update({"message": {"chat": {"id": 8, "type": "private"}, "text": f"/start {code}"}})  # one-time code
    assert tg.user(8)["buyer_id"] != "web:site-buyer"
    gw = env["gw"]["shop-a"]
    co = tools.run("checkout", {"shop_id": "shop-a", "items": [{"offer_id": "a1", "quantity": 1}]}, "web:site-buyer", "test")["result"]
    p = tools.run("payment_init", {"order_id": co["order_id"], "cart_hash": co["cart_hash"]}, "web:site-buyer", "test")["result"]
    gw.settle(p["payment_id"], "succeeded")
    tools.run("payment_finish", {"order_id": co["order_id"]}, "web:site-buyer", "test")
    paid = [m for m in msgs(bot, 7) if "Оплачено" in m["text"]]
    assert len(paid) == 1 and co["order_id"] in paid[0]["text"]
    assert not [m for m in msgs(bot, 8) if "Оплачено" in m["text"]]  # another buyer's chat hears nothing


def test_search_and_buy_in_chat(bot: Any, env: Any) -> None:
    tg.handle_update({"message": {"chat": {"id": 9, "type": "private"}, "text": "перфоратор до 7000"}})
    res = msgs(bot, 9)[-1]
    assert "Перфоратор Альфа" in res["text"] and "Бета" not in res["text"]  # 7 290 > 7 000
    buy = res["reply_markup"]["inline_keyboard"][0][0]
    tg.handle_update({"callback_query": {"id": "q", "data": buy["callback_data"], "message": {"chat": {"id": 9}}}})
    order = msgs(bot, 9)[-1]
    assert "Сумма зафиксирована" in order["text"] and "6 490 ₽" in order["text"]
    assert order["reply_markup"]["inline_keyboard"][0][0]["url"].startswith("https://pay.test/")
    other = tg.handle_update({"callback_query": {"id": "q", "data": buy["callback_data"], "message": {"chat": {"id": 10}}}})
    assert other is None and not msgs(bot, 10)  # someone else's button does nothing


def test_watch_from_chat_and_fired_notification(bot: Any, env: Any) -> None:
    tg.handle_update({"message": {"chat": {"id": 11, "type": "private"}, "text": "перфоратор Альфа"}})
    w = msgs(bot, 11)[-1]["reply_markup"]["inline_keyboard"][0][1]
    tg.handle_update({"callback_query": {"id": "q", "data": w["callback_data"], "message": {"chat": {"id": 11}}}})
    tg.handle_update({"message": {"chat": {"id": 11, "type": "private"}, "text": "6000"}})
    assert "Слежу" in msgs(bot, 11)[-1]["text"]
    import copy

    import conftest

    from app.catalog import importer
    from app.orders import watch
    offers = copy.deepcopy(conftest.OFFERS_A)
    offers[0]["price"] = "5900.00"
    importer.import_offers("shop-a", offers)
    watch.check_all()
    fired = msgs(bot, 11)[-1]
    assert "Цена упала" in fired["text"] and fired["reply_markup"]["inline_keyboard"][0][0]["text"] == "💳 Оплатить"


def test_webhook_needs_secret(bot: Any) -> None:
    pytest.importorskip("mcp.server.mcpserver")
    from fastapi.testclient import TestClient

    from app import main
    c = TestClient(main.app)
    assert c.post("/tg/webhook", json={"update_id": 1}).status_code == 403
    assert c.post("/tg/webhook", json={"update_id": 1}, headers={"X-Telegram-Bot-Api-Secret-Token": tg.secret()}).status_code == 200
