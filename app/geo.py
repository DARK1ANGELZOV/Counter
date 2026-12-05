"""Places and distances: «рядом с Сипайлово» → coordinates → distance to each shop's pickup point.

Geocoding uses OpenStreetMap Nominatim (public data, ≤1 request per second, results cached forever
in SQLite). Only place names are sent — the buyer's own text about a district, or a shop's pickup
address — never anything about the buyer.
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
from typing import Any

import httpx

from app.db import connect, dumps, now

NOMINATIM = "https://nominatim.openstreetmap.org/search"
UA = "prilavok-mvp/1.0 (+https://counter.techgems.ru)"
AREA_CATEGORIES = {"place", "boundary"}  # a town, district or region («Сипайлово», «Уфа», «Башкортостан»)
ADDRESS_CATEGORIES = AREA_CATEGORIES | {"highway", "building", "landuse"}  # «ул. Ленина, 5»
_ADDRESS = re.compile(r"\d|(?:ул|улица|пр|проспект|пер|переулок|шоссе|бульвар|д)\.?", re.I)
_lock = threading.Lock()
_last = [0.0]
# Speech recognition often changes the ending of district names («Сипайлова» → «Сипайлово»);
# when the exact text is not found we retry with these normalized variants.
# Also case endings from speech: «в Уфу/Уфе» → «Уфа», «Черниковки» → «Черниковка», «Башкортостане» → «Башкортостан».
_ENDINGS = [(r"ова\b", "ово"), (r"ева\b", "ево"), (r"ина\b", "ино"), (r"ки\b", "ка"), (r"([^оеи])е\b", r"\1а"),
            (r"у\b", "а"), (r"ане\b", "ан"), (r"ах\b", "")]


def _ensure_table() -> None:
    with connect() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS geocache (q TEXT PRIMARY KEY, found INTEGER NOT NULL, lat REAL, lon REAL, "
                     "display TEXT, ts REAL NOT NULL)")


def _key(q: str) -> str:
    return re.sub(r"\s+", " ", q.lower().replace("ё", "е")).strip(" ,.")


def _fetch(q: str) -> dict[str, Any] | None:
    with _lock:
        wait = 1.05 - (time.monotonic() - _last[0])
        if wait > 0:
            time.sleep(wait)
        try:
            r = httpx.get(NOMINATIM, params={"q": q, "format": "jsonv2", "limit": 5, "countrycodes": "ru",
                                             "accept-language": "ru"}, headers={"User-Agent": UA}, timeout=8)
            data = r.json() if r.status_code == 200 else []
        except (httpx.HTTPError, ValueError):
            return None
        finally:
            _last[0] = time.monotonic()
    # A place is a settlement, district, region, street or building — not an organisation that happens
    # to match («Уфу» would otherwise be the abbreviation of a university in another city).
    allowed = ADDRESS_CATEGORIES if _ADDRESS.search(q) else AREA_CATEGORIES
    data = [d for d in data if d.get("category") in allowed]
    if not data:
        return {}
    d = data[0]
    return {"lat": float(d["lat"]), "lon": float(d["lon"]), "display": d.get("display_name", q)}


def geocode(q: str) -> dict[str, Any] | None:
    """{"lat","lon","display"} or None. Network errors are not cached; 'not found' is."""
    q = (q or "").strip()[:160]
    if len(q) < 3:
        return None
    _ensure_table()
    variants = [q]
    for pat, rep in _ENDINGS:  # each rule on the original, then all rules together
        v = re.sub(pat, rep, q, flags=re.I)
        if v != q and v not in variants:
            variants.append(v)
    combined = q
    for pat, rep in _ENDINGS:
        combined = re.sub(pat, rep, combined, flags=re.I)
    if combined not in variants:
        variants.append(combined)
    variants = variants[:6]  # Nominatim allows 1 request per second
    for v in variants:
        k = _key(v)
        with connect() as conn:
            row = conn.execute("SELECT found, lat, lon, display FROM geocache WHERE q=?", (k,)).fetchone()
        if row is not None:
            if row[0]:
                return {"lat": row[1], "lon": row[2], "display": row[3], "query": v}
            continue
        res = _fetch(v)
        if res is None:
            return None  # network problem: say "could not check", do not cache
        with connect() as conn:
            conn.execute("INSERT OR REPLACE INTO geocache(q, found, lat, lon, display, ts) VALUES (?,?,?,?,?,?)",
                         (k, 1 if res else 0, res.get("lat"), res.get("lon"), res.get("display"), now()))
        if res:
            return res | {"query": v}
    return None


def km(a: dict[str, Any], b: dict[str, Any]) -> float:
    r = 6371.0
    p1, p2 = math.radians(a["lat"]), math.radians(b["lat"])
    dp, dl = p2 - p1, math.radians(b["lon"] - a["lon"])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.asin(math.sqrt(h)), 1)


def shop_point(shop_id: str) -> dict[str, Any] | None:
    """Coordinates of a shop's pickup point: stored lat/lon, else geocoded from its address and saved."""
    with connect() as conn:
        row = conn.execute("SELECT pickup_json FROM shops WHERE shop_id=?", (shop_id,)).fetchone()
    pickup = json.loads(row[0] or "null") if row else None
    if not pickup:
        return None
    if pickup.get("lat") is not None:
        return pickup
    q = pickup.get("geo_query") or pickup.get("address")
    g = geocode(q) if q else None
    if not g:
        return None
    pickup.update(lat=g["lat"], lon=g["lon"], geo_display=g["display"])
    with connect() as conn:
        conn.execute("UPDATE shops SET pickup_json=? WHERE shop_id=?", (dumps(pickup), shop_id))
    return pickup
