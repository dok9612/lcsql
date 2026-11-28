"""The database: one SQLite file, opened per call site. See schema.sql for what is stored."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from . import config

SCHEMA = Path(__file__).with_name("schema.sql")

# Columns added to a table after databases with that table already existed: (table, column, declaration).
# schema.sql declares them too (for a new database); `connect` adds them to an old one. New tables need no entry.
ADDED_COLUMNS = [
    ("block", "milestone", "TEXT NOT NULL DEFAULT ''"),
    ("problem", "asks", "REAL NOT NULL DEFAULT 0"),
    ("problem", "planned", "INTEGER NOT NULL DEFAULT 0"),
    ("attempt", "grade", "TEXT NOT NULL DEFAULT ''"),
    ("attempt", "miss", "TEXT NOT NULL DEFAULT ''"),
    ("attempt", "help", "TEXT NOT NULL DEFAULT ''"),
    ("attempt", "graded", "INTEGER NOT NULL DEFAULT 0"),
]


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    """A connection with rows as sqlite3.Row, foreign keys on and WAL. Creates the schema on first use and adds
    the columns an older database lacks."""
    p = Path(path) if path else config.DB_PATH
    if str(p) != ":memory:":
        p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(p), timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    if str(p) != ":memory:":
        con.execute("PRAGMA journal_mode = WAL")
    con.executescript(SCHEMA.read_text())
    _migrate(con)
    return con


def _migrate(con: sqlite3.Connection) -> None:
    """Bring a database made by an earlier schema.sql up to date. Idempotent: it adds only what is missing."""
    for table, column, decl in ADDED_COLUMNS:
        if column in {r[1] for r in con.execute(f"PRAGMA table_info({table})")}:
            continue
        try:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
            con.commit()
        except sqlite3.OperationalError as e:            # another process added it between the check and the ALTER
            if "duplicate column name" not in str(e):
                raise


def rows(con: sqlite3.Connection, sql: str, args: tuple | dict = ()) -> list[dict]:
    return [dict(r) for r in con.execute(sql, args)]


def one(con: sqlite3.Connection, sql: str, args: tuple | dict = ()) -> dict | None:
    r = con.execute(sql, args).fetchone()
    return dict(r) if r else None


def jload(text: str | None, default):
    """JSON column -> value; `default` when the column is empty or not JSON."""
    if not text:
        return default
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


def jdump(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def meta_get(con: sqlite3.Connection, key: str, default: str = "") -> str:
    r = con.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return r[0] if r else default


def meta_set(con: sqlite3.Connection, key: str, value: str) -> None:
    con.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value))
