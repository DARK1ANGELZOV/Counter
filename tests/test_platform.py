"""Platform guarantees: privacy of public endpoints, rate limits, trusted client address, health,
schema migrations, backups, logs without secrets, production config checks."""
from __future__ import annotations

import json
import logging
import sqlite3
from typing import Any

import pytest

from app import db
from app.mcp import tools

ADMIN = "t" * 32


@pytest.fixture()
def client(env: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    pytest.importorskip("mcp.server.mcpserver")
    from fastapi.testclient import TestClient

    from app.config import get_settings
    from app.security import ratelimit
    monkeypatch.setenv("PRILAVOK_ADMIN_TOKEN", ADMIN)
    get_settings.cache_clear()
    ratelimit.reset_all()
    from app import main
    yield TestClient(main.app)
    ratelimit.reset_all()


def _order(buyer: str = "web:priv") -> dict[str, Any]:
    co = tools.run("checkout", {"shop_id": "shop-a", "items": [{"offer_id": "a1", "quantity": 1}]},
                     buyer, "test")["result"]
    tools.run("payment_init", {"order_id": co["order_id"], "cart_hash": co["cart_hash"]}, buyer, "test")
    return co


# ---------------- privacy of public endpoints
def test_all_orders_are_operator_only(client: Any) -> None:
    _order()
    assert client.get("/api/orders").status_code == 401
    r = client.get("/api/orders", headers={"X-Admin-Token": ADMIN})
    assert r.status_code == 200 and len(r.json()) == 1


def test_public_audit_and_events_are_redacted(client: Any) -> None:
    co = _order()
    public = client.get("/api/audit").json()
    assert public and all(set(e) <= {"id", "ts", "kind", "source", "tool", "status", "duration_ms"} for e in public)
    blob = json.dumps(public, ensure_ascii=False)
    assert co["order_id"] not in blob and "web:priv" not in blob and "confirmation_url" not in blob
    full = client.get("/api/audit", headers={"X-Admin-Token": ADMIN}).json()
    assert co["order_id"] in json.dumps(full, ensure_ascii=False)  # the operator still sees everything
    from app.analytics import events as ev
    ev.track("search_performed", buyer_id="web:priv", session_id="s_secret", order_id=co["order_id"])
    pub_ev = client.get("/api/events/recent").json()
    assert pub_ev and "s_secret" not in json.dumps(pub_ev) and "web:priv" not in json.dumps(pub_ev)


def test_unknown_session_is_404_not_503(client: Any) -> None:
    r = client.get("/api/chat/s_doesnotexist")
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"


# ---------------- rate limits and the trusted client address
def test_rate_limiter_window_and_bounded_memory() -> None:
    from app.security.ratelimit import RateLimiter
    lim = RateLimiter("t", 2, window_s=60, max_keys=3)
    assert lim.allow("a", 0) and lim.allow("a", 1) and not lim.allow("a", 2)
    assert lim.allow("a", 61)  # the window slides
    for i in range(10):
        lim.allow(f"ip{i}", 100)
    assert len(lim) == 3  # a flood of addresses cannot grow memory without bound


def test_forged_real_ip_does_not_dodge_limits(client: Any) -> None:
    from app.security import ratelimit
    n = ratelimit.LIMITS["chat_session"].limit
    codes = [client.post("/api/chat/session", headers={"X-Real-IP": f"10.0.0.{i}"}).status_code for i in range(n + 1)]
    assert codes[-1] == 429 and set(codes[:-1]) == {200}  # header ignored: the peer is not our nginx


def test_client_ip_trusts_header_only_from_local_proxy() -> None:
    from starlette.requests import Request

    from app.security.net import client_ip

    def req(peer: str) -> Request:
        return Request({"type": "http", "client": (peer, 1), "headers": [(b"x-real-ip", b"203.0.113.7")]})
    assert client_ip(req("127.0.0.1")) == "203.0.113.7"
    assert client_ip(req("198.51.100.1")) == "198.51.100.1"


# ---------------- simulator page
def test_simulator_page_escapes_feed_text(client: Any) -> None:
    with db.connect() as conn:
        conn.execute("INSERT INTO sim_payments(payment_id,shop_id,amount,currency,description,status,created_at) "
                     "VALUES ('sim-x','shop-a','100.00','RUB','<script>alert(1)</script>, товар','pending',0)")
    html = client.get("/sim/checkout/sim-x").text
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html and "СИМУЛЯТОР" in html


# ---------------- video page
def test_video_page_is_served_and_degrades_without_media(client: Any) -> None:
    r = client.get("/video")
    assert r.status_code == 200 and "prilavok_algo_60s.mp4" in r.text and "prilavok_demo.mp4" in r.text
    assert "Видео на этом сервере не установлено" in r.text      # the page itself handles a missing file


# ---------------- health
def test_health_and_readiness(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import get_settings
    assert client.get("/healthz").json() == {"status": "ok"}
    from app import worker
    worker.STATE.started_at, worker.STATE.last_tick_at = 0.0, 0.0
    r = client.get("/readyz")
    assert r.status_code == 503 and r.json()["checks"]["database"]["ok"] is True  # worker not started
    worker.STATE.started_at = __import__("time").time()
    r = client.get("/readyz")
    assert r.status_code == 200 and r.json()["checks"]["database"]["schema_version"] == db.SCHEMA_VERSION
    monkeypatch.setenv("PRILAVOK_WORKER", "false")
    get_settings.cache_clear()
    r = client.get("/readyz")
    assert r.status_code == 200 and r.json()["checks"]["worker"] == {"ok": True, "disabled": True}
    worker.STATE.started_at = 0.0


def test_request_id_is_returned_and_kept(client: Any) -> None:
    assert len(client.get("/healthz").headers["x-request-id"]) >= 8
    assert client.get("/healthz", headers={"X-Request-ID": "trace-12345678"}).headers["x-request-id"] == "trace-12345678"
    assert client.get("/healthz", headers={"X-Request-ID": "bad id\n"}).headers["x-request-id"] != "bad id\n"


def test_access_log_has_route_template_not_session_id(client: Any, caplog: pytest.LogCaptureFixture) -> None:
    sid = client.post("/api/chat/session").json()["session_id"]
    with caplog.at_level(logging.INFO, logger="prilavok.access"):
        client.get(f"/api/chat/{sid}")
    lines = [getattr(r, "fields", {}) for r in caplog.records if r.name == "prilavok.access"]
    assert lines[-1]["route"] == "/api/chat/{sid}" and lines[-1]["status"] == 200
    assert sid not in caplog.text


# ---------------- schema and backups
def test_migrations_are_versioned_and_idempotent(env: Any) -> None:
    assert db.init_db() == db.SCHEMA_VERSION and db.init_db() == db.SCHEMA_VERSION
    with db.connect() as conn:
        idx = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"orders_buyer", "chat_sessions_buyer", "watches_buyer"} <= idx


def test_online_backup_is_consistent(env: Any, tmp_path: Any) -> None:
    _order("web:bk")
    out = db.backup(tmp_path / "b" / "copy.db")
    conn = sqlite3.connect(out)
    try:
        assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 1
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    finally:
        conn.close()


# ---------------- configuration
def test_production_refuses_weak_config() -> None:
    from cryptography.fernet import Fernet

    from app.config import Settings
    weak = Settings(_env_file=None, PRILAVOK_ENV="production", PRILAVOK_SECRET_KEY="x", PRILAVOK_ADMIN_TOKEN="short",
                    PRILAVOK_PUBLIC_URL="http://x", PRILAVOK_CLIENT_KEYS="bot:123")
    assert weak.is_production and len(weak.problems()) == 4
    good = Settings(_env_file=None, PRILAVOK_ENV="production", PRILAVOK_SECRET_KEY=Fernet.generate_key().decode(),
                    PRILAVOK_ADMIN_TOKEN="a" * 32, PRILAVOK_PUBLIC_URL="https://x.ru", PRILAVOK_CLIENT_KEYS="bot:" + "k" * 40)
    assert good.problems() == []


def test_backup_script_rotation(env: Any, tmp_path: Any) -> None:
    from datetime import UTC, datetime, timedelta

    from scripts import backup
    d = tmp_path / "bk"
    d.mkdir()
    out = backup.make_backup(d, "pre_deploy")
    assert out.name.endswith("-pre_deploy.db.gz") and out.stat().st_size > 0
    now = datetime(2026, 12, 6, tzinfo=UTC)
    for days in range(0, 120):  # one untagged copy per day for 4 months
        ts = (now - timedelta(days=days)).strftime("%Y%m%dT%H%M%SZ")
        (d / f"prilavok-{ts}.db.gz").write_bytes(b"x")
    backup.rotate(d, keep_daily=14, keep_weekly=8, now=now)
    left = [p for p in d.glob("prilavok-*.db.gz") if p.name.count("-") == 1]
    assert 14 <= len(left) <= 14 + 9  # two weeks of dailies + one per week for 8 weeks
    assert out.exists()  # tagged pre-deploy copies are kept 30 days


def test_english_entry_and_language_layer_on_every_page(client: Any) -> None:
    """/en opens the English version; Russian is the default; every page loads the language layer before its scripts."""
    r = client.get("/en", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/?lang=en"
    from app.api.pages import PAGES
    for path in ["/", *[f"/{p}" for p in PAGES]]:
        html = client.get(path).text
        assert '<html lang="ru">' in html and html.index("/static/i18n.js") < html.index("</head>"), path
    assert client.get("/static/i18n.js").status_code == 200
