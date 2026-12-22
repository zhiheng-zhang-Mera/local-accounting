from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from app.config import repo_root


def connect(db_path: str | Path) -> sqlite3.Connection:
    """Open a WAL SQLite connection with foreign keys enforced."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # isolation_level=None gives explicit transaction control. This is important:
    # accounting writes use BEGIN IMMEDIATE and never rely on implicit commits.
    # FastAPI may run a sync endpoint and its dependency cleanup on different
    # thread-pool workers. A connection still serves one request at a time, so
    # allow it to be closed from the cleanup worker.
    conn = sqlite3.connect(
        str(path), timeout=5.0, isolation_level=None, check_same_thread=False
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def initialize_schema(
    conn: sqlite3.Connection, schema_path: str | Path | None = None
) -> None:
    """Apply the authoritative DDL. Safe to call repeatedly on the same database."""
    path = Path(schema_path) if schema_path is not None else repo_root() / "contracts" / "schema.sql"
    sql = path.read_text(encoding="utf-8")
    conn.executescript(sql)


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Run a unit of work under SQLite's IMMEDIATE write lock."""
    if conn.in_transaction:
        raise RuntimeError("nested transaction requested")
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    else:
        if conn.in_transaction:
            conn.execute("COMMIT")
