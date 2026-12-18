"""
Dual Database Layer for DawaSetu:
- Local / Default: SQLite (zero setup, stored at backend/dawasetu.db or DAWASETU_DB_PATH)
- Cloud / Production: PostgreSQL (automatically enabled when DATABASE_URL is set)

Supports two strictly isolated workspaces in one app:
- 'demo': 10 sample PHCs + 1 district warehouse (no login, resettable)
- 'live': 2 real pilot PHCs (PIN-authenticated, never touched by demo reset/auto-seed)

Includes safe idempotent schema migrations for existing SQLite and PostgreSQL databases.
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

BACKEND_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BACKEND_DIR / "config.json"

VALID_WORKSPACES = ("demo", "live")
WORKSPACE_TABLES = (
    "facilities",
    "batches",
    "daily_consumption",
    "verifications",
    "transfers",
    "supplier_claims",
    "estimated_demand",
    "audit_logs",
    "impact_snapshots",
)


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
    run cleanly on PostgreSQL with dict-accessible rows.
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
    """Open either a PostgreSQL connection (if DATABASE_URL is set) or SQLite."""
    if is_postgres(db_path):
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:
            raise RuntimeError(
                "DATABASE_URL is set, but 'psycopg' is not installed. Run: pip install 'psycopg[binary]'"
            ) from exc

        url = get_database_url()
        if "sslmode=" not in url and "localhost" not in url and "127.0.0.1" not in url:
            sep = "&" if "?" in url else "?"
            url = f"{url}{sep}sslmode=require"

        # prepare_threshold=None ensures full compatibility with PgBouncer / Supabase poolers
        raw = psycopg.connect(url, row_factory=dict_row, prepare_threshold=None)
        return PostgresConnectionWrapper(raw)

    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def _table_statements(use_postgres: bool) -> list[str]:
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
            workspace TEXT NOT NULL DEFAULT 'demo' CHECK (workspace IN ('demo', 'live')),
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
            workspace TEXT NOT NULL DEFAULT 'demo' CHECK (workspace IN ('demo', 'live')),
            facility_id TEXT NOT NULL REFERENCES facilities(id) ON DELETE CASCADE,
            medicine_id TEXT NOT NULL REFERENCES medicines(id) ON DELETE CASCADE,
            batch_code TEXT NOT NULL,
            quantity INTEGER NOT NULL CHECK (quantity >= 0),
            expiry_date TEXT NOT NULL,
            unit_price DOUBLE PRECISION NOT NULL DEFAULT 0 CHECK (unit_price >= 0),
            supplier_name TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS daily_consumption (
            id {pk_auto},
            workspace TEXT NOT NULL DEFAULT 'demo' CHECK (workspace IN ('demo', 'live')),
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
            workspace TEXT NOT NULL DEFAULT 'demo' CHECK (workspace IN ('demo', 'live')),
            last_verified TEXT NOT NULL,
            PRIMARY KEY (facility_id, medicine_id)
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS transfers (
            id {pk_auto},
            workspace TEXT NOT NULL DEFAULT 'demo' CHECK (workspace IN ('demo', 'live')),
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
            workspace TEXT NOT NULL DEFAULT 'demo' CHECK (workspace IN ('demo', 'live')),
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
        """
        CREATE TABLE IF NOT EXISTS estimated_demand (
            workspace TEXT NOT NULL DEFAULT 'live' CHECK (workspace IN ('demo', 'live')),
            facility_id TEXT NOT NULL REFERENCES facilities(id) ON DELETE CASCADE,
            medicine_id TEXT NOT NULL REFERENCES medicines(id) ON DELETE CASCADE,
            estimated_daily_use DOUBLE PRECISION NOT NULL CHECK (estimated_daily_use >= 0),
            updated_at TEXT NOT NULL,
            updated_by TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (workspace, facility_id, medicine_id)
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS audit_logs (
            id {pk_auto},
            workspace TEXT NOT NULL DEFAULT 'demo' CHECK (workspace IN ('demo', 'live')),
            actor TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT '',
            action TEXT NOT NULL,
            details TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS impact_snapshots (
            id {pk_auto},
            workspace TEXT NOT NULL DEFAULT 'demo' CHECK (workspace IN ('demo', 'live')),
            surge_level DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            shortages_before INTEGER NOT NULL DEFAULT 0,
            shortages_after INTEGER NOT NULL DEFAULT 0,
            units_at_risk_before INTEGER NOT NULL DEFAULT 0,
            units_at_risk_after INTEGER NOT NULL DEFAULT 0,
            value_at_risk_before DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            value_at_risk_after DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            recorded_at TEXT NOT NULL
        )
        """,
    ]


def _index_statements() -> list[str]:
    return [
        "CREATE INDEX IF NOT EXISTS idx_facilities_workspace ON facilities (workspace)",
        "CREATE INDEX IF NOT EXISTS idx_batches_facility_med ON batches (facility_id, medicine_id)",
        "CREATE INDEX IF NOT EXISTS idx_batches_workspace_fac_med ON batches (workspace, facility_id, medicine_id)",
        "CREATE INDEX IF NOT EXISTS idx_consumption_facility_med_date ON daily_consumption (facility_id, medicine_id, date)",
        "CREATE INDEX IF NOT EXISTS idx_consumption_workspace_fac_med ON daily_consumption (workspace, facility_id, medicine_id)",
        "CREATE INDEX IF NOT EXISTS idx_transfers_status ON transfers (status)",
        "CREATE INDEX IF NOT EXISTS idx_transfers_workspace_status ON transfers (workspace, status)",
        "CREATE INDEX IF NOT EXISTS idx_claims_workspace ON supplier_claims (workspace)",
        "CREATE INDEX IF NOT EXISTS idx_audit_logs_workspace_id ON audit_logs (workspace, id)",
        "CREATE INDEX IF NOT EXISTS idx_impact_snapshots_workspace_id ON impact_snapshots (workspace, id)",
    ]


def _schema_statements(use_postgres: bool) -> list[str]:
    """Return full table + index DDL statements (kept compatible with existing tests)."""
    return _table_statements(use_postgres) + _index_statements()


def _migrate_workspace_columns(conn: Any, use_postgres: bool) -> None:
    """
    Safe idempotent migration for pre-existing SQLite or PostgreSQL databases:
    adds `workspace` (default 'demo') to any legacy table missing it and backfills NULL/blank rows to 'demo'.
    """
    legacy_tables = (
        "facilities",
        "batches",
        "daily_consumption",
        "verifications",
        "transfers",
        "supplier_claims",
    )
    if use_postgres:
        for table in legacy_tables:
            conn.execute(
                f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS workspace TEXT NOT NULL DEFAULT 'demo'"
            )
            conn.execute(
                f"UPDATE {table} SET workspace = 'demo' WHERE workspace IS NULL OR workspace = ''"
            )
    else:
        for table in legacy_tables:
            cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
            if "workspace" not in cols:
                conn.execute(
                    f"ALTER TABLE {table} ADD COLUMN workspace TEXT NOT NULL DEFAULT 'demo'"
                )
            conn.execute(
                f"UPDATE {table} SET workspace = 'demo' WHERE workspace IS NULL OR workspace = ''"
            )


def init_db(db_path: Path = DEFAULT_DB_PATH) -> None:
    """Create all DawaSetu tables, run safe workspace migrations, and create indexes (SQLite & Postgres)."""
    use_pg = is_postgres(db_path)
    conn = get_connection(db_path)
    try:
        for stmt in _table_statements(use_pg):
            conn.execute(stmt)
        _migrate_workspace_columns(conn, use_pg)
        for stmt in _index_statements():
            conn.execute(stmt)
        conn.commit()
    finally:
        conn.close()


def ensure_medicines(conn: Any, config: dict[str, Any] | None = None) -> None:
    """Ensure the shared medicine catalog from config.json exists without deleting existing rows."""
    cfg = config or load_config()
    for m in cfg["medicines"]:
        conn.execute(
            """
            INSERT INTO medicines (id, name, unit, default_unit_price, surge_sensitivity)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name = excluded.name,
                unit = excluded.unit,
                default_unit_price = excluded.default_unit_price,
                surge_sensitivity = excluded.surge_sensitivity
            """,
            (m["id"], m["name"], m["unit"], m["default_unit_price"], m["surge_sensitivity"]),
        )


def clear_db(
    db_path: Path = DEFAULT_DB_PATH,
    keep_medicines: bool = False,
    workspace: str = "demo",
) -> None:
    """
    Delete operational rows ONLY for the given workspace (default 'demo').
    Never deletes rows belonging to the other workspace, and never deletes shared medicines
    so foreign-key cascades cannot affect the other workspace.
    """
    if workspace not in VALID_WORKSPACES:
        raise ValueError(f"Invalid workspace: {workspace}")

    conn = get_connection(db_path)
    try:
        for table in (
            "supplier_claims",
            "transfers",
            "verifications",
            "daily_consumption",
            "batches",
            "estimated_demand",
            "impact_snapshots",
            "audit_logs",
            "facilities",
        ):
            conn.execute(f"DELETE FROM {table} WHERE workspace = ?", (workspace,))
        conn.commit()
    finally:
        conn.close()


def set_setting(conn: Any, key: str, value: str) -> None:
    """Upsert an application setting (e.g., data_mode, district_name, live:manual_distance_km)."""
    conn.execute(
        """
        INSERT INTO app_settings (key, value) VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """,
        (key, value),
    )


def delete_setting(conn: Any, key: str) -> None:
    """Remove an application setting key if present."""
    conn.execute("DELETE FROM app_settings WHERE key = ?", (key,))


def get_settings(conn: Any) -> dict[str, str]:
    """Read all key-value application settings."""
    return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM app_settings")}


def write_audit_log(
    conn: Any,
    workspace: str,
    actor: str,
    role: str,
    action: str,
    details: str = "",
) -> None:
    """Append an audit log entry scoped to a single workspace."""
    now_iso = datetime.now().isoformat(timespec="seconds")
    conn.execute(
        """
        INSERT INTO audit_logs (workspace, actor, role, action, details, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (workspace, actor, role, action, details, now_iso),
    )
