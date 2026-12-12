"""Merchant registry: onboarding without code changes, per-shop isolated credentials.

Invariant: a gateway is ONLY ever built from the shop's own row. There is no
API that accepts a token together with a foreign shop_id, and the token never
leaves this module (not to the LLM, browser, or logs).
"""
from __future__ import annotations

import json
import re
import secrets
import time
from typing import Any

from app.audit import logger as audit
from app.catalog import importer
from app.config import get_settings
from app.db import connect, dumps, now, transaction
from app.errors import NotFound, PolicyBlocked, PrilavokError, ValidationFailed
from app.payments.gateway import Gateway, SimulatorGateway, YooKassaMCPGateway
from app.security import crypto

REQUIRED_TOOLS = {"create_payment", "get_payment", "get_payments_list"}
_TRANSLIT = str.maketrans("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
                          "abvgdeejzijklmnoprstufhccss_y_eua")

# Test hook: lets tests/benchmarks inject a fake gateway per shop.
_GATEWAY_OVERRIDES: dict[str, Gateway] = {}


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower().translate(_TRANSLIT)).strip("-")[:24] or "shop"
    return f"{s}-{secrets.token_hex(2)}"


def public_shop(row: dict[str, Any]) -> dict[str, Any]:
    with connect() as conn:
        n = conn.execute("SELECT COUNT(*) FROM offers WHERE shop_id=?", (row["shop_id"],)).fetchone()[0]
    return {
        "shop_id": row["shop_id"], "name": row["name"], "feed_url": row["feed_url"],
        "payment_mode": row["payment_mode"], "status": row["status"],
        "token_fingerprint": row.get("token_fingerprint"),
        "mcp_tools": json.loads(row["tools_json"] or "[]"),
        "checks": json.loads(row["checks_json"] or "[]"),
        "pickup": json.loads(row["pickup_json"] or "null"),
        "offers": n, "last_import_at": row.get("last_import_at"), "onboarding_ms": row.get("onboarding_ms"),
        "api_enrichment": bool(row.get("api_shop_id")),
        "receipt": json.loads(row.get("receipt_json") or "null") or {"enabled": False},
        "payment_methods": payment_methods(row),
        "choose_method": row["payment_mode"] == "yookassa_api",
        "webhook_url": f"{get_settings().public_base_url.rstrip('/')}/webhooks/yookassa/{row['shop_id']}",
        "webhook": _webhook_stats(row["shop_id"]),
        "import_stats": json.loads(row.get("import_stats_json") or "null"),
    }


# What the buyer can pay with. The shop declares it in its cabinet (YooKassa enables methods per contract); without a
# declaration we show the two methods every YooKassa shop has. In MCP mode the method is chosen on the YooKassa page;
# in API mode the buyer chooses it on our side.
DEFAULT_METHODS = ["bank_card", "yoo_money"]
METHOD_NAMES = {"bank_card": "Банковская карта", "yoo_money": "ЮMoney", "sberbank": "SberPay", "tinkoff_bank": "T-Pay", "sbp": "СБП"}


def payment_methods(shop: dict[str, Any]) -> list[str]:
    if shop.get("payment_mode") == "simulator":
        return ["bank_card"]
    got = json.loads(shop.get("payment_methods_json") or "null")
    return [m for m in (got or DEFAULT_METHODS) if m in METHOD_NAMES]


def set_payment_methods(shop_id: str, methods: list[str]) -> list[str]:
    clean = [m for m in dict.fromkeys(methods) if m in METHOD_NAMES]
    if not clean:
        raise ValidationFailed("Нужен хотя бы один способ оплаты")
    with transaction() as conn:
        conn.execute("UPDATE shops SET payment_methods_json=? WHERE shop_id=?", (dumps(clean), shop_id))
    return clean


def _webhook_stats(shop_id: str) -> dict[str, Any]:
    from app.payments.service import webhook_stats
    return webhook_stats(shop_id)


def get_shop(shop_id: str) -> dict[str, Any]:
    with connect() as conn:
        r = conn.execute("SELECT * FROM shops WHERE shop_id=?", (shop_id,)).fetchone()
    if r is None:
        raise NotFound(f"Магазин {shop_id} не подключён")
    return _virtual(dict(r))


def _virtual(d: dict[str, Any]) -> dict[str, Any]:
    """A shop connected through the YooKassa REST API is stored as payment_mode='yookassa_mcp' + gateway='api' (the old
    CHECK constraint of the table allows only two modes); everyone reading a shop sees payment_mode='yookassa_api'."""
    if d.get("gateway") == "api":
        d["payment_mode"] = "yookassa_api"
    return d


def list_shops() -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM shops ORDER BY created_at").fetchall()
    return [public_shop(_virtual(dict(r))) for r in rows]


def gateway_for(shop_id: str) -> Gateway:
    if shop_id in _GATEWAY_OVERRIDES:
        return _GATEWAY_OVERRIDES[shop_id]
    shop = get_shop(shop_id)
    if shop["payment_mode"] == "simulator":
        return SimulatorGateway(shop_id)
    if shop["payment_mode"] == "yookassa_api":
        from app.payments.api_gateway import YooKassaAPIGateway
        if not (shop.get("api_shop_id") and shop.get("api_secret_enc")):
            raise PolicyBlocked("У магазина нет ключа API ЮKassa")
        return YooKassaAPIGateway(shop_id, shop["api_shop_id"], crypto.decrypt(shop["api_secret_enc"]))
    if not shop.get("token_enc"):
        raise PolicyBlocked("У магазина нет MCP-токена ЮKassa")
    return YooKassaMCPGateway(shop_id, crypto.decrypt(shop["token_enc"]), shop.get("gateway_id"))


def api_credentials(shop_id: str) -> tuple[str, str] | None:
    shop = get_shop(shop_id)
    if shop.get("api_shop_id") and shop.get("api_secret_enc"):
        return shop["api_shop_id"], crypto.decrypt(shop["api_secret_enc"])
    return None


def connect_shop(*, name: str, feed_url: str, payment_mode: str, mcp_token: str | None = None,
                 gateway_id: str | None = None, api_shop_id: str | None = None, api_secret: str | None = None,
                 pickup_address: str | None = None, receipts: bool = False, tax_system_code: int = 1,
                 vat_code: int = 1) -> dict[str, Any]:
    """Onboarding wizard backend. Every step is a recorded check; time is measured, not claimed."""
    if not (1 <= int(tax_system_code) <= 6 and 1 <= int(vat_code) <= 12):
        raise ValidationFailed("Код системы налогообложения 1–6, код ставки НДС 1–12")
    receipt_cfg = {"enabled": bool(receipts), "tax_system_code": int(tax_system_code), "vat_code": int(vat_code)}
    t_start = time.monotonic()
    name = (name or "").strip()[:80]
    if not name:
        raise ValidationFailed("Укажите название магазина")
    if payment_mode not in ("yookassa_mcp", "yookassa_api", "simulator"):
        raise ValidationFailed("payment_mode: yookassa_mcp | yookassa_api | simulator")
    if payment_mode == "yookassa_api" and not ((api_shop_id or "").strip() and (api_secret or "").strip()):
        raise ValidationFailed("Для режима API ЮKassa нужны shopId и секретный ключ магазина")
    if payment_mode == "simulator" and not get_settings().allow_simulator:
        raise PolicyBlocked("Режим симулятора отключён на этом сервере")
    if payment_mode == "yookassa_mcp" and not (mcp_token or "").strip():
        raise ValidationFailed("Для режима yookassa_mcp нужен MCP-токен ЮKassa")

    checks: list[dict[str, Any]] = []
    from app.analytics.events import track
    track("shop_connect_started", payment_mode=payment_mode)

    def step(title: str, fn: Any) -> Any:
        t0 = time.monotonic()
        try:
            res = fn()
            checks.append({"check": title, "ok": True, "ms": int((time.monotonic() - t0) * 1000)})
            return res
        except PrilavokError as e:
            checks.append({"check": title, "ok": False, "error": e.message,
                           "ms": int((time.monotonic() - t0) * 1000)})
            e.details["checks"] = checks
            raise

    try:
        raw = step("Фид доступен", lambda: importer.fetch_feed(feed_url))
        parsed = step("Фид разобран (YML или CSV)", lambda: importer.parse_feed(raw))
        if not parsed["offers"]:
            checks.append({"check": "В фиде есть товары", "ok": False, "error": "0 предложений"})
            raise ValidationFailed("В фиде нет корректных предложений", checks=checks)
    except PrilavokError as e:
        track("shop_connect_failed", error=e.code, stage="feed", steps=checks,
              total_ms=int((time.monotonic() - t_start) * 1000))
        raise
    checks.append({"check": f"В фиде {len(parsed['offers'])} предложений", "ok": True, "ms": 0})

    shop_id = _slug(name)
    token = (mcp_token or "").strip()
    with transaction() as conn:
        conn.execute(
            "INSERT INTO shops(shop_id,name,feed_url,payment_mode,token_enc,token_fingerprint,gateway_id,"
            "api_shop_id,api_secret_enc,status,pickup_json,created_at,receipt_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (shop_id, name, feed_url, "yookassa_mcp" if payment_mode == "yookassa_api" else payment_mode,
             crypto.encrypt(token) if token else None, crypto.fingerprint(token) if token else None,
             (gateway_id or "").strip() or None, (api_shop_id or "").strip() or None,
             crypto.encrypt(api_secret.strip()) if api_secret and api_secret.strip() else None,
             "pending", dumps({"address": pickup_address or "адрес самовывоза уточняет магазин"}), now(),
             dumps(receipt_cfg)),
        )
        if payment_mode == "yookassa_api":
            conn.execute("UPDATE shops SET gateway='api' WHERE shop_id=?", (shop_id,))
    try:
        gw = gateway_for(shop_id)
        if payment_mode == "yookassa_api":
            me = step("API ЮKassa: ключ принят (GET /me)", lambda: gw.call("me", {}))
            got = [m for m in (me.get("payment_methods") or []) if isinstance(m, str) and m in METHOD_NAMES]
            if got:
                set_payment_methods(shop_id, got)
            checks.append({"check": "Тестовый магазин" if me.get("test") else "Боевой магазин", "ok": True, "ms": 0})
        tools = step("MCP: tools/list" if payment_mode != "yookassa_api" else "API: операции платежей", gw.list_tools)
        names = sorted({t.get("name", "") for t in tools})
        from app.payments.gateway import canonical
        missing = REQUIRED_TOOLS - {canonical(n) for n in names}
        if missing:
            checks.append({"check": "Нужные инструменты MCP", "ok": False, "error": f"нет: {sorted(missing)}"})
            raise PolicyBlocked(f"В MCP магазина нет инструментов {sorted(missing)}")
        checks.append({"check": f"MCP: {len(names)} инструментов, обязательные есть", "ok": True, "ms": 0})
        n = step("Каталог импортирован", lambda: importer.import_offers(shop_id, parsed["offers"], parsed["stats"]))
        with transaction() as conn:
            conn.execute("UPDATE shops SET status='active', tools_json=?, checks_json=?, onboarding_ms=? WHERE shop_id=?",
                         (dumps(names), dumps(checks), int((time.monotonic() - t_start) * 1000), shop_id))
    except PrilavokError as e:
        with transaction() as conn:
            conn.execute("UPDATE shops SET status='failed', checks_json=? WHERE shop_id=?", (dumps(checks), shop_id))
        track("shop_connect_failed", shop_id=shop_id, error=e.code, steps=checks,
              total_ms=int((time.monotonic() - t_start) * 1000))
        raise
    track("shop_connect_finished", shop_id=shop_id, payment_mode=payment_mode, steps=checks, offers=n,
          total_ms=int((time.monotonic() - t_start) * 1000))
    audit.log(kind="onboarding", source="local", status="ok", shop_id=shop_id, tool="connect_shop",
              args={"name": name, "feed_url": feed_url, "payment_mode": payment_mode}, result={"offers": n})
    return public_shop(get_shop(shop_id))


def reimport(shop_id: str) -> int:
    shop = get_shop(shop_id)
    parsed = importer.parse_feed(importer.fetch_feed(shop["feed_url"]))
    n = importer.import_offers(shop_id, parsed["offers"], parsed["stats"])
    from app.orders import watch
    watch.check_all()  # new prices: maybe a поручение can be fulfilled now
    return n


def disable_shop(shop_id: str) -> None:
    with transaction() as conn:
        conn.execute("UPDATE shops SET status='disabled' WHERE shop_id=?", (shop_id,))
