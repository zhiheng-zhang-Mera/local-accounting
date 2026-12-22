from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.config import repo_root
from app.db.connection import connect, initialize_schema
from app.db.seed import seed_ledger


@pytest.fixture(scope="session")
def repo() -> Path:
    return repo_root()


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "ledger.db"


@pytest.fixture
def empty_db(db_path: Path) -> sqlite3.Connection:
    conn = connect(db_path)
    initialize_schema(conn)
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture
def seeded_db(empty_db: sqlite3.Connection) -> sqlite3.Connection:
    seed_ledger(empty_db)
    return empty_db
