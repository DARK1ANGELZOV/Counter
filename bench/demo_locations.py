"""Demo shops' pickup points in Ufa (SYNTHETIC: the demo shops are fictional, points are labelled «демо-точка»).

Used to demonstrate «где дешевле рядом с Сипайлово». Real shops enter their own pickup address when connecting.
Usage: python -m bench.demo_locations
"""
from __future__ import annotations

from app import geo
from app.db import connect, dumps

POINTS = {
    "ИнструментПро": ("Уфа, мкр. Сипайлово — демо-точка самовывоза", "Сипайлово, Уфа"),
    "СтройДвор": ("Уфа, Черниковка — демо-точка самовывоза", "Черниковка, Уфа"),
    "ТехноДом": ("Уфа, Зелёная Роща — демо-точка самовывоза", "Зелёная Роща, Уфа"),
    "Дача и Сад": ("Уфа, Затон — демо-точка самовывоза", "Затон, Уфа"),
    "СпортЛайн": ("Уфа, Сипайлово — демо-точка самовывоза", "Сипайлово, Уфа"),
}


def main() -> None:
    with connect() as conn:
        shops = conn.execute("SELECT shop_id, name FROM shops WHERE status='active'").fetchall()
    for shop_id, name in shops:
        key = next((k for k in POINTS if name.startswith(k)), None)
        if not key:
            continue
        address, query = POINTS[key]
        g = geo.geocode(query)
        if not g:
            print(name, "— место не найдено на карте:", query)
            continue
        pickup = {"address": address, "geo_query": query, "lat": g["lat"], "lon": g["lon"], "geo_display": g["display"],
                  "demo": True}
        with connect() as conn:
            conn.execute("UPDATE shops SET pickup_json=? WHERE shop_id=?", (dumps(pickup), shop_id))
        print(name, "→", address, f"({g['lat']:.4f}, {g['lon']:.4f})")


if __name__ == "__main__":
    main()
