"""Unified parameterized DB adapter supporting local SQLite and Supabase PostgreSQL.

- Interactive UI uses PostgreSQL when DATABASE_URL is configured (and valid, not a placeholder).
- Isolated CLI benchmarks, subprocess workers, and unit tests always use local temp SQLite paths
  so test runs never pollute live cloud state.
"""

from __future__ import annotations

import os
import re
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

PLACEHOLDER_TOKENS = ("[YOUR-DATABASE-PASSWORD]", "<password>", "YOUR_PASSWORD", "REPLACE_ME")

# Process-level registry so DDL CREATE TABLE IF NOT EXISTS runs once per Postgres DB, not on every rerun.
_INITIALIZED_PG_SCHEMAS: set[tuple[str, str]] = set()
_INIT_LOCK = threading.Lock()

# Thread-local persistent psycopg connections to avoid paying a ~1.5s TLS handshake on every query.
_THREAD_LOCAL = threading.local()


def schema_initialized(pg_url: str, component: str) -> bool:
    with _INIT_LOCK:
        return (pg_url, component) in _INITIALIZED_PG_SCHEMAS


def mark_schema_initialized(pg_url: str, component: str) -> None:
    with _INIT_LOCK:
        _INITIALIZED_PG_SCHEMAS.add((pg_url, component))


def resolve_database_url(explicit_url: str | None = None) -> str | None:
    """Return a valid Postgres URL from argument or DATABASE_URL env var, else None."""
    raw = (explicit_url if explicit_url is not None else os.getenv("DATABASE_URL", "")).strip()
    if not raw:
        return None
    if any(tok in raw for tok in PLACEHOLDER_TOKENS):
        return None
    if raw.startswith(("postgres://", "postgresql://")):
        return raw
    return None


def _to_pg_sql(sql: str) -> str:
    """Convert SQLite '?' placeholders to psycopg '%s' placeholders and handle minor syntax diffs."""
    out = sql.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGSERIAL PRIMARY KEY")
    out = re.sub(r"\?", "%s", out)
    # Translate SQLite INSERT OR REPLACE INTO -> caller handles ON CONFLICT explicitly for PG where needed.
    return out


class _PgConnectionAdapter:
    """Minimal sqlite3-like interface over a psycopg v3 connection with dict rows."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> Any:
        pg_sql = _to_pg_sql(sql)
        cur = self._conn.cursor()
        cur.execute(pg_sql, tuple(params) if params else None)
        return cur

    def executescript(self, script: str) -> None:
        cur = self._conn.cursor()
        for stmt in script.split(";"):
            s = stmt.strip()
            if s:
                cur.execute(_to_pg_sql(s))

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()


@contextmanager
def open_db_connection(
    sqlite_path: Path | str,
    database_url: str | None = None,
) -> Iterator[tuple[str, Any]]:
    """Yield ('postgres' | 'sqlite', conn) and ALWAYS commit/rollback + close cleanly."""
    pg_url = resolve_database_url(database_url)
    if pg_url:
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:
            raise RuntimeError(
                "DATABASE_URL is set to PostgreSQL, but psycopg is not installed. "
                "Run: pip install 'psycopg[binary]>=3.2.0'"
            ) from exc

        conns: dict[str, Any] = getattr(_THREAD_LOCAL, "pg_conns", {})
        raw_conn = conns.get(pg_url)
        if raw_conn is None or getattr(raw_conn, "closed", True):
            raw_conn = psycopg.connect(pg_url, row_factory=dict_row, connect_timeout=10)
            conns[pg_url] = raw_conn
            _THREAD_LOCAL.pg_conns = conns

        adapter = _PgConnectionAdapter(raw_conn)
        try:
            yield "postgres", adapter
            raw_conn.commit()
        except Exception:
            try:
                raw_conn.rollback()
            except Exception:
                # Connection likely dropped; evict so next call reconnects cleanly.
                conns.pop(pg_url, None)
            raise
        return

    path = Path(sqlite_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15.0)
    conn.row_factory = sqlite3.Row
    try:
        yield "sqlite", conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
