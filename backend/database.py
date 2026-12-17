"""
Dual Database Layer for DawaSetu:
- Local / Default: SQLite (zero setup, stored at backend/dawasetu.db or DAWASETU_DB_PATH)
- Cloud / Production: Supabase PostgreSQL (automatically enabled when DATABASE_URL is set)

Both backends expose the exact same tiny connection interface (execute, executemany, commit, close)
and return dict-like rows so main.py and seed.py work identically on SQLite and Supabase Postgres.
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any, Iterable

BACKEND_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BACKEND_DIR / "config.json"


def get_database_url() -> str:
    """Return PostgreSQL DATABASE_URL if configured in environment, else empty string."""
    url = os.environ.get("DATABASE_URL", "").strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    return url


def is_postgres(db_path: Path | None = None) -> bool:
    """
    Use PostgreSQL when DATABASE_URL is set AND no explicit custom sqlite db_path
    override was passed (so pytest isolated temp sqlite files always use SQLite).
    """
    if db_path is not None and db_path != DEFAULT_DB_PATH:
        return False
    return bool(get_database_url())


def get_default_db_path() -> Path:
    """Resolve SQLite path from DAWASETU_DB_PATH env var or fall back to backend/dawasetu.db."""
    env_path = os.environ.get("DAWASETU_DB_PATH", "").strip()
    if env_path:
        path = Path(env_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path
    return BACKEND_DIR / "dawasetu.db"


DEFAULT_DB_PATH = get_default_db_path()


def load_config(config_path: Path = CONFIG_PATH) -> dict[str, Any]:
    """Load medicine definitions, surge sensitivities, and policy thresholds."""
    with open(config_path, "r", encoding="utf-8") as f:
        return json.load(f)


class PostgresConnectionWrapper:
    """
    Thin adapter around a psycopg v3 connection so queries written with `?` placeholders
    run cleanly on Supabase PostgreSQL with dict-accessible rows.
    """

    def __init__(self, raw_conn: Any):
        self._conn = raw_conn
        self.backend = "postgres"

    @staticmethod
    def _adapt_sql(sql: str) -> str:
        # Our queries never put literal '?' inside string constants, so direct ? -> %s is safe.
        return sql.replace("?", "%s")

    def execute(self, sql: str, params: Iterable[Any] | None = None):
        cur = self._conn.cursor()
        if params is None:
            cur.execute(self._adapt_sql(sql))
        else:
            cur.execute(self._adapt_sql(sql), tuple(params))
        return cur

    def executemany(self, sql: str, seq_of_params: Iterable[Iterable[Any]]):
        cur = self._conn.cursor()
        cur.executemany(self._adapt_sql(sql), [tuple(p) for p in seq_of_params])
        return cur

    def commit(self) -> None:
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()


def get_connection(db_path: Path = DEFAULT_DB_PATH) -> Any:
    """Open either a Supabase PostgreSQL connection (if DATABASE_URL is set) or SQLite."""
    if is_postgres(db_path):
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:
            raise RuntimeError(
                "DATABASE_URL is set, but 'psycopg' is not installed. Run: pip install 'psycopg[binary]'"
            ) from exc

        url = get_database_url()
        # Supabase requires SSL; add sslmode=require if not already present in the URI
        if "sslmode=" not in url:
            sep = "&" if "?" in url else "?"
            url = f"{url}{sep}sslmode=require"

        # prepare_threshold=None ensures full compatibility with Supabase Transaction Pooler (PgBouncer)
        raw = psycopg.connect(url, row_factory=dict_row, prepare_threshold=None)
        return PostgresConnectionWrapper(raw)

    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def _schema_statements(use_postgres: bool) -> list[str]:
    pk_auto = "SERIAL PRIMARY KEY" if use_postgres else "INTEGER PRIMARY KEY AUTOINCREMENT"
    return [
        """
        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS facilities (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            type TEXT NOT NULL CHECK (type IN ('warehouse', 'phc')),
            lat DOUBLE PRECISION NOT NULL,
            lon DOUBLE PRECISION NOT NULL,
            block TEXT NOT NULL DEFAULT ''
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS medicines (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            unit TEXT NOT NULL,
            default_unit_price DOUBLE PRECISION NOT NULL,
            surge_sensitivity DOUBLE PRECISION NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS batches (
            id TEXT PRIMARY KEY,
            facility_id TEXT NOT NULL REFERENCES facilities(id) ON DELETE CASCADE,
            medicine_id TEXT NOT NULL REFERENCES medicines(id) ON DELETE CASCADE,
            batch_code TEXT NOT NULL,
            quantity INTEGER NOT NULL CHECK (quantity >= 0),
            expiry_date TEXT NOT NULL,
            unit_price DOUBLE PRECISION NOT NULL CHECK (unit_price >= 0),
            supplier_name TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS daily_consumption (
            id {pk_auto},
            facility_id TEXT NOT NULL REFERENCES facilities(id) ON DELETE CASCADE,
            medicine_id TEXT NOT NULL REFERENCES medicines(id) ON DELETE CASCADE,
            date TEXT NOT NULL,
            quantity_used INTEGER NOT NULL CHECK (quantity_used >= 0),
            is_stockout INTEGER NOT NULL DEFAULT 0 CHECK (is_stockout IN (0, 1)),
            UNIQUE (facility_id, medicine_id, date)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS verifications (
            facility_id TEXT NOT NULL REFERENCES facilities(id) ON DELETE CASCADE,
            medicine_id TEXT NOT NULL REFERENCES medicines(id) ON DELETE CASCADE,
            last_verified TEXT NOT NULL,
            PRIMARY KEY (facility_id, medicine_id)
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS transfers (
            id {pk_auto},
            batch_id TEXT NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
            medicine_id TEXT NOT NULL REFERENCES medicines(id) ON DELETE CASCADE,
            source_facility_id TEXT NOT NULL REFERENCES facilities(id) ON DELETE CASCADE,
            target_facility_id TEXT NOT NULL REFERENCES facilities(id) ON DELETE CASCADE,
            quantity INTEGER NOT NULL CHECK (quantity > 0),
            distance_km DOUBLE PRECISION NOT NULL,
            reason TEXT NOT NULL,
            transfer_type TEXT NOT NULL CHECK (transfer_type IN ('warehouse_to_phc', 'phc_to_phc')),
            status TEXT NOT NULL CHECK (status IN ('Pending', 'Approved', 'Dispatched', 'Received', 'Rejected')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS supplier_claims (
            id {pk_auto},
            batch_id TEXT NOT NULL UNIQUE REFERENCES batches(id) ON DELETE CASCADE,
            facility_id TEXT NOT NULL REFERENCES facilities(id) ON DELETE CASCADE,
            medicine_id TEXT NOT NULL REFERENCES medicines(id) ON DELETE CASCADE,
            supplier_name TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            value_inr DOUBLE PRECISION NOT NULL,
            status TEXT NOT NULL DEFAULT 'Not raised' CHECK (status IN ('Not raised', 'Raised', 'Replaced')),
            updated_at TEXT NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_batches_facility_med ON batches (facility_id, medicine_id)",
        "CREATE INDEX IF NOT EXISTS idx_consumption_facility_med_date ON daily_consumption (facility_id, medicine_id, date)",
        "CREATE INDEX IF NOT EXISTS idx_transfers_status ON transfers (status)",
    ]


def init_db(db_path: Path = DEFAULT_DB_PATH) -> None:
    """Create all DawaSetu tables if they do not already exist (works on SQLite & Postgres)."""
    use_pg = is_postgres(db_path)
    conn = get_connection(db_path)
    try:
        for stmt in _schema_statements(use_pg):
            conn.execute(stmt)
        conn.commit()
    finally:
        conn.close()


def clear_db(db_path: Path = DEFAULT_DB_PATH, keep_medicines: bool = False) -> None:
    """Delete operational rows (optionally keeping medicines when initializing a live district)."""
    conn = get_connection(db_path)
    try:
        for table in ("supplier_claims", "transfers", "verifications", "daily_consumption", "batches", "facilities"):
            conn.execute(f"DELETE FROM {table}")
        if not keep_medicines:
            conn.execute("DELETE FROM medicines")
        conn.commit()
    finally:
        conn.close()


def set_setting(conn: Any, key: str, value: str) -> None:
    """Upsert an application setting (e.g., data_mode, district_name)."""
    conn.execute(
        """
        INSERT INTO app_settings (key, value) VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """,
        (key, value),
    )


def get_settings(conn: Any) -> dict[str, str]:
    """Read all key-value application settings."""
    return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM app_settings")}
