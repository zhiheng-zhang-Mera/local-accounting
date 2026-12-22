from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.db.connection import connect, initialize_schema
from app.db.seed import seed_ledger
from app.domain.accounting_engine.engine import AccountingError


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class LedgerManager:
    """Local registry of one-SQLite-file-per-ledger accounting books."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.ledgers_dir = self.data_dir / "ledgers"
        self.registry_path = self.ledgers_dir / "registry.json"
        self.attachments_dir = self.data_dir / "attachments"
        self._lock = threading.RLock()
        self.ledgers_dir.mkdir(parents=True, exist_ok=True)
        self.attachments_dir.mkdir(parents=True, exist_ok=True)
        if not self.registry_path.exists():
            self._write_registry([])

    def _read_registry(self) -> list[dict[str, Any]]:
        try:
            data = json.loads(self.registry_path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            return []

    def _write_registry(self, rows: list[dict[str, Any]]) -> None:
        temp = self.registry_path.with_suffix(".json.tmp")
        temp.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(self.registry_path)

    def list_ledgers(self) -> list[dict[str, Any]]:
        return self._read_registry()

    def get_ledger(self, ledger_id: str) -> dict[str, Any]:
        for ledger in self._read_registry():
            if ledger["id"] == ledger_id:
                return ledger
        raise AccountingError("LEDGER_NOT_FOUND", f"账套 {ledger_id} 不存在", status_code=404)

    def db_path(self, ledger_id: str) -> Path:
        self.get_ledger(ledger_id)
        return self.ledgers_dir / f"{ledger_id}.db"

    def create_ledger(self, name: str, company_name: str) -> dict[str, Any]:
        with self._lock:
            ledger_id = str(uuid.uuid4())
            now = utc_now()
            ledger = {
                "id": ledger_id,
                "name": name,
                "company_name": company_name or name,
                "created_at": now,
                "updated_at": now,
            }
            db_path = self.ledgers_dir / f"{ledger_id}.db"
            conn = None
            try:
                conn = connect(db_path)
                initialize_schema(conn)
                seed_ledger(conn)
            except Exception:
                if conn is not None:
                    conn.close()
                for suffix in ("", "-wal", "-shm"):
                    try:
                        Path(str(db_path) + suffix).unlink()
                    except OSError:
                        pass
                raise
            finally:
                if conn is not None and not conn.in_transaction:
                    try:
                        conn.close()
                    except Exception:
                        pass
            rows = self._read_registry()
            rows.append(ledger)
            self._write_registry(rows)
            return ledger

    def update_ledger(self, ledger_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            rows = self._read_registry()
            for ledger in rows:
                if ledger["id"] == ledger_id:
                    if changes.get("name") is not None:
                        ledger["name"] = changes["name"]
                    if changes.get("company_name") is not None:
                        ledger["company_name"] = changes["company_name"]
                    ledger["updated_at"] = utc_now()
                    self._write_registry(rows)
                    return ledger
            raise AccountingError("LEDGER_NOT_FOUND", f"账套 {ledger_id} 不存在", status_code=404)
