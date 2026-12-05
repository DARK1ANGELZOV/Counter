"""YML (Yandex Market Language) feed importer with SSRF and size protection."""
from __future__ import annotations

import ipaddress
import json
import socket
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlparse

import httpx
from defusedxml import ElementTree as ET

from app.audit import logger as audit
from app.db import now, transaction
from app.errors import UpstreamError, ValidationFailed

MAX_FEED_BYTES = 20 * 1024 * 1024
MAX_OFFERS = 50_000
ALLOWED_INTERNAL_HOSTS: set[str] = set()  # filled by app for its own demo feeds


def _check_url(url: str) -> None:
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ValidationFailed("URL фида должен начинаться с http:// или https://")
    if p.hostname in ALLOWED_INTERNAL_HOSTS:
        return
    try:
        infos = socket.getaddrinfo(p.hostname, None)
    except socket.gaierror as e:
        raise ValidationFailed(f"Не удалось разрешить хост {p.hostname}") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise ValidationFailed("URL фида указывает на внутренний адрес — запрещено (SSRF)")


def fetch_feed(url: str) -> bytes:
    _check_url(url)
    try:
        with httpx.stream("GET", url, timeout=20, follow_redirects=False) as r:
            if r.status_code != 200:
                raise UpstreamError(f"Фид вернул HTTP {r.status_code}")
            chunks: list[bytes] = []
            size = 0
            for chunk in r.iter_bytes():
                size += len(chunk)
                if size > MAX_FEED_BYTES:
                    raise ValidationFailed("Фид больше 20 МБ")
                chunks.append(chunk)
    except httpx.HTTPError as e:
        raise UpstreamError(f"Не удалось скачать фид: {e}") from e
    return b"".join(chunks)


def _txt(el: Any, tag: str) -> str | None:
    child = el.find(tag)
    if child is None or child.text is None:
        return None
    return child.text.strip() or None


def _options(el: Any, tag: str) -> list[dict[str, Any]] | None:
    """YML <delivery-options>/<pickup-options>: [{cost, days, order_before}]"""
    box = el.find(tag)
    if box is None:
        return None
    out = []
    for opt in box.findall("option"):
        try:
            cost = Decimal((opt.get("cost") or "").replace(",", "."))
        except InvalidOperation:
            continue
        if cost < 0:
            continue
        out.append({"cost": f"{cost.quantize(Decimal('0.01'))}", "days": opt.get("days"),
                    "order_before": opt.get("order-before")})
    return out


def parse_yml(data: bytes) -> dict[str, Any]:
    try:
        root = ET.fromstring(data)
    except Exception as e:  # defusedxml raises several types
        raise ValidationFailed(f"Фид не является корректным XML: {e}") from e
    shop = root.find("shop")
    if root.tag != "yml_catalog" or shop is None:
        raise ValidationFailed("Это не YML-фид: нет yml_catalog/shop")
    categories = {c.get("id"): (c.text or "").strip() for c in shop.findall("categories/category")}
    shop_delivery = _options(shop, "delivery-options")
    shop_pickup = _options(shop, "pickup-options")
    offers: list[dict[str, Any]] = []
    rejected: dict[str, int] = {}

    def reject(reason: str) -> None:
        rejected[reason] = rejected.get(reason, 0) + 1

    all_offers = shop.findall("offers/offer")
    for o in all_offers:
        if len(offers) >= MAX_OFFERS:
            reject("превышен лимит офферов")
            continue
        oid = o.get("id")
        name = _txt(o, "name")
        if not name:
            parts = [_txt(o, "typePrefix"), _txt(o, "vendor"), _txt(o, "model")]
            name = " ".join(p for p in parts if p) or None
        price_raw = _txt(o, "price")
        if not oid:
            reject("нет id")
            continue
        if not name:
            reject("нет названия")
            continue
        if not price_raw:
            reject("нет цены")
            continue
        try:
            price = Decimal(price_raw.replace(",", "."))
        except InvalidOperation:
            reject("некорректная цена")
            continue
        if price <= 0:
            reject("цена ≤ 0")
            continue
        oldprice: str | None = None
        old_raw = _txt(o, "oldprice")
        if old_raw:
            try:
                old = Decimal(old_raw.replace(",", "."))
                if old > price:  # only a real discount is shown
                    oldprice = f"{old.quantize(Decimal('0.01'))}"
            except InvalidOperation:
                pass
        avail_attr = o.get("available")
        available: int | None
        if avail_attr is None:
            available = None  # feed does not say -> "requires confirmation"
        else:
            available = 1 if avail_attr.lower() == "true" else 0
        currency = (_txt(o, "currencyId") or "RUB").upper()
        if currency == "RUR":
            currency = "RUB"
        params = {p.get("name"): (p.text or "").strip() for p in o.findall("param") if p.get("name")}
        delivery_flag = (_txt(o, "delivery") or "").lower()
        pickup_flag = (_txt(o, "pickup") or "").lower()
        # False = explicitly not available, None = feed has no rules, list = rules from the feed
        delivery: Any = False if delivery_flag == "false" else (_options(o, "delivery-options") or shop_delivery)
        pickup: Any = False if pickup_flag == "false" else (_options(o, "pickup-options") or shop_pickup)
        offers.append({
            "offer_id": oid[:80], "name": name[:300],
            "description": (_txt(o, "description") or "")[:2000],
            "price": f"{price.quantize(Decimal('0.01'))}", "oldprice": oldprice, "currency": currency,
            "url": _txt(o, "url"), "available": available, "vendor": _txt(o, "vendor"),
            "category": categories.get(_txt(o, "categoryId") or "", None), "params": params,
            "delivery": delivery, "pickup": pickup,
        })
    n = len(offers) or 1
    stats = {
        "in_feed": len(all_offers), "accepted": len(offers), "rejected": rejected,
        "coverage": {
            "availability": round(sum(o["available"] is not None for o in offers) / n, 3),
            "description": round(sum(bool(o["description"]) for o in offers) / n, 3),
            "params": round(sum(bool(o["params"]) for o in offers) / n, 3),
            "delivery_rules": round(sum(bool(o["delivery"]) for o in offers) / n, 3),
            "pickup_rules": round(sum(bool(o["pickup"]) for o in offers) / n, 3),
            "discount": round(sum(bool(o["oldprice"]) for o in offers) / n, 3),
        },
        "shop_delivery": shop_delivery, "shop_pickup": shop_pickup,
    }
    return {"name": _txt(shop, "name") or _txt(shop, "company"), "offers": offers, "stats": stats}


def import_offers(shop_id: str, offers: list[dict[str, Any]], stats: dict[str, Any] | None = None) -> int:
    ts = now()
    with transaction() as conn:
        conn.execute("DELETE FROM offers_fts WHERE shop_id=?", (shop_id,))
        conn.execute("DELETE FROM offers WHERE shop_id=?", (shop_id,))
        for o in offers:
            params_json = json.dumps(o["params"], ensure_ascii=False)
            conn.execute(
                "INSERT INTO offers(shop_id,offer_id,name,description,price,currency,url,available,vendor,category,"
                "params_json,updated_at,oldprice,delivery_json,pickup_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (shop_id, o["offer_id"], o["name"], o["description"], o["price"], o["currency"], o["url"],
                 o["available"], o["vendor"], o["category"], params_json, ts, o.get("oldprice"),
                 json.dumps(o.get("delivery"), ensure_ascii=False), json.dumps(o.get("pickup"), ensure_ascii=False)),
            )
            conn.execute(
                "INSERT INTO offers_fts(shop_id,offer_id,name,description,vendor,category,params) VALUES (?,?,?,?,?,?,?)",
                (shop_id, o["offer_id"], o["name"], o["description"], o["vendor"] or "", o["category"] or "",
                 " ".join(f"{k} {v}" for k, v in o["params"].items())),
            )
        conn.execute("UPDATE shops SET last_import_at=? WHERE shop_id=?", (ts, shop_id))
        if stats is not None:
            conn.execute("UPDATE shops SET import_stats_json=? WHERE shop_id=?",
                         (json.dumps(stats, ensure_ascii=False), shop_id))
    audit.log(kind="catalog", source="local", status="ok", shop_id=shop_id, tool="import_yml",
              args={"offers": len(offers)}, result=None)
    if stats is not None:
        from app.analytics.events import track
        track("catalog_imported", shop_id=shop_id, accepted=stats["accepted"], in_feed=stats["in_feed"],
              rejected=stats["rejected"], coverage=stats["coverage"])
    return len(offers)
