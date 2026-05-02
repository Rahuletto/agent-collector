"""SQLite connection helper. The single entry point for all DB access.

Per AGENTS.md: nothing else opens SQLite directly. Use `get_db()` everywhere.
First call bootstraps the schema from `schema.sql`. Idempotent.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from backend import config

_SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"
_initialised = False


def _ensure_schema(conn: sqlite3.Connection) -> None:
    """Run schema.sql once per process. CREATE TABLE IF NOT EXISTS makes it safe."""
    global _initialised
    if _initialised:
        return
    sql = _SCHEMA_PATH.read_text()
    conn.executescript(sql)
    conn.commit()
    _initialised = True


@contextmanager
def get_db() -> Iterator[sqlite3.Connection]:
    """Yield a SQLite connection with row access by name and FK enforcement.

    Commits on clean exit, rolls back on exception. Always closes the connection.
    Bootstraps the schema on first use.
    """
    config.DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        _ensure_schema(conn)
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
