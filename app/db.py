"""SQLite storage (WAL + FTS5). One short-lived connection per unit of work."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from app.config import get_settings

_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS shops (
    shop_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    feed_url TEXT NOT NULL,
    payment_mode TEXT NOT NULL CHECK (payment_mode IN ('yookassa_mcp','simulator')),
    token_enc TEXT,
    token_fingerprint TEXT,
    gateway_id TEXT,
    api_shop_id TEXT,
    api_secret_enc TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    tools_json TEXT,
    checks_json TEXT,
    pickup_json TEXT,
    created_at REAL NOT NULL,
    last_import_at REAL,
    onboarding_ms INTEGER
);
CREATE TABLE IF NOT EXISTS offers (
    shop_id TEXT NOT NULL REFERENCES shops(shop_id),
    offer_id TEXT NOT NULL,
    name TEXT NOT NULL,
    description TEXT,
    price TEXT NOT NULL,
    currency TEXT NOT NULL,
    url TEXT,
    available INTEGER,
    vendor TEXT,
    category TEXT,
    params_json TEXT,
    updated_at REAL NOT NULL,
    PRIMARY KEY (shop_id, offer_id)
);
CREATE VIRTUAL TABLE IF NOT EXISTS offers_fts USING fts5(
    shop_id UNINDEXED, offer_id UNINDEXED, name, description, vendor, category, params,
    tokenize = 'unicode61 remove_diacritics 2'
);
CREATE TABLE IF NOT EXISTS orders (
    order_id TEXT PRIMARY KEY,
    shop_id TEXT NOT NULL REFERENCES shops(shop_id),
    buyer_id TEXT NOT NULL,
    status TEXT NOT NULL,
    items_json TEXT NOT NULL,
    total TEXT NOT NULL,
    currency TEXT NOT NULL,
    cart_hash TEXT NOT NULL,
    fulfillment_json TEXT,
    hold_reason TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS payment_attempts (
    attempt_id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT NOT NULL REFERENCES orders(order_id),
    shop_id TEXT NOT NULL,
    attempt_no INTEGER NOT NULL,
    status TEXT NOT NULL,
    payment_id TEXT,
    amount TEXT NOT NULL,
    currency TEXT NOT NULL,
    description TEXT NOT NULL,
    trace_token TEXT NOT NULL,
    confirmation_url TEXT,
    cancel_party TEXT,
    cancel_reason TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    UNIQUE (order_id, attempt_no)
);
-- At most ONE active attempt per order: the core anti-duplicate guarantee.
CREATE UNIQUE INDEX IF NOT EXISTS one_active_attempt
    ON payment_attempts(order_id) WHERE status IN ('creating','pending','unknown');
CREATE UNIQUE INDEX IF NOT EXISTS uniq_payment_id ON payment_attempts(payment_id) WHERE payment_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS order_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT NOT NULL,
    ts REAL NOT NULL,
    event TEXT NOT NULL,
    data_json TEXT
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,
    source TEXT NOT NULL,
    shop_id TEXT,
    actor TEXT,
    tool TEXT,
    args_json TEXT,
    result_json TEXT,
    status TEXT NOT NULL,
    duration_ms INTEGER
);
CREATE INDEX IF NOT EXISTS audit_ts ON audit(id DESC);
CREATE TABLE IF NOT EXISTS chat_sessions (
    session_id TEXT PRIMARY KEY,
    buyer_id TEXT NOT NULL,
    messages_json TEXT NOT NULL,
    transcript_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS webhook_events (
    dedupe_key TEXT PRIMARY KEY,
    shop_id TEXT NOT NULL,
    received_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sim_payments (
    payment_id TEXT PRIMARY KEY,
    shop_id TEXT NOT NULL,
    amount TEXT NOT NULL,
    currency TEXT NOT NULL,
    description TEXT NOT NULL,
    status TEXT NOT NULL,
    cancel_reason TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    name TEXT NOT NULL,
    session_id TEXT,
    buyer_id TEXT,
    channel TEXT,
    shop_id TEXT,
    order_id TEXT,
    experiment_task_id INTEGER,
    props_json TEXT
);
CREATE INDEX IF NOT EXISTS events_name ON events(name, ts);
CREATE INDEX IF NOT EXISTS events_session ON events(session_id, ts);
CREATE INDEX IF NOT EXISTS events_buyer ON events(buyer_id, ts);
CREATE TABLE IF NOT EXISTS experiment_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    participant TEXT NOT NULL,
    arm TEXT NOT NULL CHECK (arm IN ('A','B')),
    task_id TEXT NOT NULL,
    session_id TEXT,
    started_at REAL NOT NULL,
    finished_at REAL,
    report_json TEXT,
    ratings_json TEXT
);
CREATE TABLE IF NOT EXISTS refunds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT NOT NULL REFERENCES orders(order_id),
    shop_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    amount TEXT NOT NULL,
    lines_json TEXT NOT NULL,
    delivery TEXT,
    reason TEXT,
    status TEXT NOT NULL,
    requested_by TEXT,
    decided_by TEXT,
    payment_id TEXT,
    refund_id TEXT UNIQUE,
    trace TEXT NOT NULL,
    note TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
-- At most ONE refund per order is being created in YooKassa at a time (MCP has no idempotence key).
CREATE UNIQUE INDEX IF NOT EXISTS one_active_refund ON refunds(order_id) WHERE status IN ('creating','unknown');
CREATE TABLE IF NOT EXISTS tg_users (
    chat_id INTEGER PRIMARY KEY, buyer_id TEXT NOT NULL, session_id TEXT NOT NULL, ai_mode INTEGER DEFAULT 0,
    notify INTEGER DEFAULT 1, contact TEXT, pending TEXT, pending_data TEXT, last_query TEXT, linked_at REAL);
CREATE INDEX IF NOT EXISTS tg_users_buyer ON tg_users(buyer_id);
CREATE TABLE IF NOT EXISTS tg_link_codes (code TEXT PRIMARY KEY, buyer_id TEXT NOT NULL, session_id TEXT NOT NULL,
    expires_at REAL NOT NULL, used_at REAL);
CREATE TABLE IF NOT EXISTS tg_callbacks (id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL, data TEXT NOT NULL,
    created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS tg_reminders (order_id TEXT PRIMARY KEY, sent_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS tg_support (admin_chat INTEGER NOT NULL, admin_msg INTEGER NOT NULL, user_chat INTEGER NOT NULL,
    created_at REAL NOT NULL, PRIMARY KEY (admin_chat, admin_msg));
CREATE TABLE IF NOT EXISTS watches (
    id INTEGER PRIMARY KEY AUTOINCREMENT, buyer_id TEXT NOT NULL, query TEXT, shop_id TEXT, offer_id TEXT,
    max_price TEXT NOT NULL, quantity INTEGER NOT NULL DEFAULT 1, max_total TEXT NOT NULL, contact TEXT,
    auto_saved_id INTEGER, status TEXT NOT NULL, created_by TEXT NOT NULL, created_at REAL NOT NULL, expires_at REAL NOT NULL,
    updated_at REAL, last_check_at REAL, checks INTEGER DEFAULT 0, triggered_at REAL, order_id TEXT, note TEXT);
CREATE INDEX IF NOT EXISTS watches_active ON watches(status);
CREATE TABLE IF NOT EXISTS mcp_economy (
    day TEXT NOT NULL, shop_id TEXT NOT NULL, tool_calls INTEGER DEFAULT 0, http_requests INTEGER DEFAULT 0,
    cache_hits INTEGER DEFAULT 0, sessions_reused INTEGER DEFAULT 0, updated_at REAL, PRIMARY KEY (day, shop_id));
CREATE TABLE IF NOT EXISTS saved_methods (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    buyer_id TEXT NOT NULL,
    shop_id TEXT NOT NULL,
    payment_method_id TEXT NOT NULL,
    title TEXT NOT NULL,
    source_order TEXT,
    consent_text TEXT NOT NULL,
    created_at REAL NOT NULL,
    revoked_at REAL,
    UNIQUE (buyer_id, shop_id, payment_method_id)
);
CREATE TABLE IF NOT EXISTS bench_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    ts REAL NOT NULL,
    summary_json TEXT NOT NULL
);
"""


def _db_file() -> str:
    path = Path(get_settings().db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return str(path)


# Columns added after the first deploy (idempotent, kept for databases created before versioning).
LEGACY_COLUMNS = {
    "offers": [("oldprice", "TEXT"), ("delivery_json", "TEXT"), ("pickup_json", "TEXT")],
    "shops": [("delivery_json", "TEXT"), ("import_stats_json", "TEXT"), ("receipt_json", "TEXT"), ("merchant_key_hash", "TEXT"),
              ("payment_methods_json", "TEXT"), ("gateway", "TEXT")],
    "orders": [("channel", "TEXT"), ("subtotal", "TEXT"), ("delivery_cost", "TEXT"), ("session_id", "TEXT"),
               ("contact_json", "TEXT")],
    "chat_sessions": [("experiment_task_id", "INTEGER"), ("scope_shop", "TEXT")],
    "payment_attempts": [("kind", "TEXT"), ("invoice_id", "TEXT"), ("save_method", "TEXT")],
    "webhook_events": [("event", "TEXT"), ("ip", "TEXT")],
}

# Versioned migrations: applied in order, each in its own transaction, the version is stored in
# PRAGMA user_version. Append only; never edit a migration that has shipped.
MIGRATIONS: list[tuple[int, str]] = [
    (1, "-- baseline: SCHEMA + LEGACY_COLUMNS"),
    (2, """
        CREATE INDEX IF NOT EXISTS orders_buyer ON orders(buyer_id, created_at);
        CREATE INDEX IF NOT EXISTS orders_status ON orders(status, updated_at);
        CREATE INDEX IF NOT EXISTS orders_shop ON orders(shop_id, created_at);
        CREATE INDEX IF NOT EXISTS chat_sessions_buyer ON chat_sessions(buyer_id, updated_at);
        CREATE INDEX IF NOT EXISTS order_events_order ON order_events(order_id, ts);
        CREATE INDEX IF NOT EXISTS refunds_order ON refunds(order_id);
        CREATE INDEX IF NOT EXISTS refunds_status ON refunds(status, created_at);
        CREATE INDEX IF NOT EXISTS watches_buyer ON watches(buyer_id, status);
        CREATE INDEX IF NOT EXISTS saved_methods_buyer ON saved_methods(buyer_id, shop_id);
        CREATE INDEX IF NOT EXISTS webhook_events_shop ON webhook_events(shop_id, received_at);
    """),
    (3, """
        -- the worker's reconciliation (app/payments/sync.py) reads the oldest open items every tick
        CREATE INDEX IF NOT EXISTS attempts_open ON payment_attempts(status, updated_at);
        CREATE INDEX IF NOT EXISTS refunds_open ON refunds(status, updated_at);
    """),
    (4, """
        -- sign-in with VK ID / Yandex ID: an external account is linked to one buyer_id (orders, cards, watches stay with it)
        CREATE TABLE IF NOT EXISTS buyer_accounts (provider TEXT NOT NULL, subject TEXT NOT NULL, buyer_id TEXT NOT NULL,
            name TEXT, avatar TEXT, created_at REAL NOT NULL, last_login_at REAL NOT NULL, PRIMARY KEY (provider, subject));
        CREATE INDEX IF NOT EXISTS buyer_accounts_buyer ON buyer_accounts(buyer_id);
        CREATE TABLE IF NOT EXISTS oauth_states (state TEXT PRIMARY KEY, provider TEXT NOT NULL, verifier TEXT NOT NULL,
            session_id TEXT, created_at REAL NOT NULL);
        -- migration 3 opened with a comment and its first index was skipped on databases that ran it
        CREATE INDEX IF NOT EXISTS attempts_open ON payment_attempts(status, updated_at)
    """),
]
SCHEMA_VERSION = MIGRATIONS[-1][0]


def init_db() -> int:
    """Create / upgrade the schema. Safe to run on every start and from several processes. Returns the version."""
    with connect() as conn:
        conn.executescript(SCHEMA)
        for table, cols in LEGACY_COLUMNS.items():
            have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
            for col, typ in cols:
                if col not in have:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
        for version, sql in MIGRATIONS:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if conn.execute("PRAGMA user_version").fetchone()[0] < version:
                    # comment lines are dropped first: a statement that opens with a comment used to be skipped whole
                    clean = "\n".join(ln for ln in sql.splitlines() if not ln.strip().startswith("--"))
                    for stmt in (x.strip() for x in clean.split(";")):
                        if stmt:
                            conn.execute(stmt)
                    conn.execute(f"PRAGMA user_version = {int(version)}")
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        return int(conn.execute("PRAGMA user_version").fetchone()[0])


def backup(dest: str | Path) -> Path:
    """Consistent online copy of the live database (SQLite backup API: safe while the app writes)."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with connect() as src:
        out = sqlite3.connect(str(dest))
        try:
            src.backup(out)
            ok = out.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            out.close()
    if ok != "ok":
        dest.unlink(missing_ok=True)
        raise RuntimeError(f"backup integrity check failed: {ok}")
    return dest


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    with _lock:
        conn = sqlite3.connect(_db_file(), timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        # synchronous stays FULL (default): the payment-attempt journal must survive a power cut
        try:
            yield conn
        finally:
            conn.close()


@contextmanager
def transaction() -> Iterator[sqlite3.Connection]:
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise


def now() -> float:
    return time.time()


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str)


def row_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None
