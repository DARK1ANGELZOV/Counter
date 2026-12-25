"""Read-only view of the Prilavok catalog: active shops, live price and stock, the same product merged across shops."""
from __future__ import annotations

import json
import re
import sqlite3
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.catalog import match
from app.catalog.search import offer_public
from labs.recommender.taxonomy import PC_KINDS, kind_of

_TOOLS = ("rotary_hammer", "drill", "grinder")   # tools carry a real model code («D25133K»); elsewhere the name is the identity


def product_key(name: str, kind: str | None) -> str:
    """The same product in different shops → the same key."""
    if kind in _TOOLS and (codes := match.codes(name)):
        return f"{kind}|{match.brand(name) or ''}|{'+'.join(sorted(codes))}"
    clean = re.sub(r"\(демо\)", " ", match.norm(name))
    return f"{kind}|{' '.join(re.findall(r'[0-9a-zа-я.]+', clean))}"


class Catalog:
    """Opened with SQLite mode=ro: a write is refused by the database itself. Every load() reads the current rows."""

    def __init__(self, db_path: str | Path) -> None:
        self.uri = f"{Path(db_path).resolve().as_uri()}?mode=ro"

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.uri, uri=True, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def load(self) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT o.*, s.name AS shop_name FROM offers o JOIN shops s ON s.shop_id=o.shop_id "
                                "WHERE s.status='active' AND o.currency='RUB' ORDER BY o.shop_id, o.offer_id").fetchall()
        finally:
            conn.close()
        out = []
        for r in rows:
            kind = kind_of(r["name"])
            pub = offer_public(r)
            out.append({"shop_id": r["shop_id"], "offer_id": r["offer_id"], "shop_name": r["shop_name"], "name": r["name"],
                        "kind": kind, "key": product_key(r["name"], kind), "vendor": r["vendor"] or "", "category": r["category"],
                        "price": Decimal(str(r["price"])), "available": r["available"], "availability": pub["availability"],
                        "total": Decimal(pub["total_with_cheapest_fulfillment"] or str(r["price"])),
                        "fulfillment": pub["cheapest_fulfillment"], "params": json.loads(r["params_json"] or "{}"),
                        "url": r["url"], "updated_at": r["updated_at"], "is_pc": kind in PC_KINDS})
        return out
