from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

from app.config import Settings
from app.db.connection import connect
from app.services.ledger_manager import LedgerManager

SETTINGS = Settings.from_env()
LEDGER_MANAGER = LedgerManager(SETTINGS.data_dir)


def get_manager() -> LedgerManager:
    return LEDGER_MANAGER


def get_ledger_conn(ledger_id: str) -> Iterator[sqlite3.Connection]:
    path: Path = LEDGER_MANAGER.db_path(ledger_id)
    conn = connect(path)
    try:
        yield conn
    finally:
        conn.close()
