"""A throwaway catalog database from demo_feeds/ (the real importer, the real schema). Never the product's own database."""
from __future__ import annotations

import os
from pathlib import Path

FEEDS = Path(__file__).resolve().parents[2] / "demo_feeds"


def build(path: Path) -> Path:
    if path.exists():
        raise FileExistsError(f"{path} уже существует: демо-каталог создаётся только в новом файле")
    os.environ["PRILAVOK_ENV_FILE"] = ""
    os.environ["PRILAVOK_DB_PATH"] = str(path)
    from app.config import get_settings
    get_settings.cache_clear()
    from app import db
    from app.catalog import importer
    db.init_db()
    for f in sorted(FEEDS.glob("*.yml")):
        parsed = importer.parse_feed(f.read_bytes())
        with db.connect() as conn:
            conn.execute("INSERT INTO shops(shop_id,name,feed_url,payment_mode,status,created_at,pickup_json) VALUES (?,?,?,?,?,?,?)",
                         (f.stem, parsed["name"], "https://example.org/" + f.name, "simulator", "active", 0, '{"address": "demo"}'))
        importer.import_offers(f.stem, parsed["offers"], parsed["stats"])
    return path
