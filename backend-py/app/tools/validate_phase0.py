from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Any

from app.config import repo_root
from app.db.connection import connect, initialize_schema
from app.db.seed import load_seed_bundle, seed_ledger

EXPECTED_TABLES = {
    "schema_meta",
    "accounts",
    "aux_items",
    "accounting_periods",
    "cash_flow_items",
    "vouchers",
    "voucher_lines",
    "opening_balances",
    "monthly_opening_records",
    "voucher_templates",
    "voucher_template_lines",
    "audit_logs",
    "bank_import_batches",
    "bank_statements",
    "customer_companies",
    "customer_company_totals",
    "customer_trades",
    "customer_cash_flows",
}


def run_phase0_gate(
    schema_path: Path, seeds_dir: Path, *, work_dir: Path
) -> dict[str, Any]:
    db_path = work_dir / "phase0-gate.db"
    conn = connect(db_path)
    try:
        initialize_schema(conn, schema_path)
        initialize_schema(conn, schema_path)

        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        missing_tables = sorted(EXPECTED_TABLES - tables)
        if missing_tables:
            raise AssertionError(f"missing tables after initialization: {missing_tables}")

        bundle = load_seed_bundle(seeds_dir)
        seed_ledger(conn, seeds_dir)
        seed_ledger(conn, seeds_dir)

        account_count = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
        root_count = conn.execute(
            "SELECT COUNT(*) FROM accounts WHERE parent_code IS NULL"
        ).fetchone()[0]
        leaf_count = conn.execute(
            "SELECT COUNT(*) FROM accounts WHERE is_leaf = 1"
        ).fetchone()[0]
        flow_count = conn.execute("SELECT COUNT(*) FROM cash_flow_items").fetchone()[0]
        orphan_count = conn.execute(
            """
            SELECT COUNT(*) FROM accounts child
            LEFT JOIN accounts parent ON parent.code = child.parent_code
            WHERE child.parent_code IS NOT NULL AND parent.code IS NULL
            """
        ).fetchone()[0]
        fk_errors = [tuple(row) for row in conn.execute("PRAGMA foreign_key_check")]
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        schema_version = conn.execute(
            "SELECT value FROM schema_meta WHERE key = 'schema_version'"
        ).fetchone()[0]

        if orphan_count != 0:
            raise AssertionError(f"seed has {orphan_count} orphan account nodes")
        if fk_errors:
            raise AssertionError(f"foreign key violations: {fk_errors}")
        if integrity != "ok":
            raise AssertionError(f"SQLite integrity_check returned {integrity!r}")
        if len(bundle.accounts) != account_count:
            raise AssertionError(
                f"seed idempotency failed: expected {len(bundle.accounts)} accounts, found {account_count}"
            )
        if len(bundle.cash_flow_items) != flow_count:
            raise AssertionError(
                f"seed idempotency failed: expected {len(bundle.cash_flow_items)} cash-flow items, found {flow_count}"
            )
        if journal_mode.lower() != "wal":
            raise AssertionError(f"expected WAL journal mode, got {journal_mode!r}")

        report_rows = {
            report["id"]: len(report["rows"])
            for report in bundle.report_formulas["reports"]
        }
        return {
            "result": "PASS",
            "schema_version": schema_version,
            "schema_reinitialized": True,
            "journal_mode": journal_mode,
            "accounts": account_count,
            "roots": root_count,
            "leaves": leaf_count,
            "orphan_nodes": orphan_count,
            "cash_flow_items": flow_count,
            "report_rows": report_rows,
        }
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    root = repo_root()
    parser = argparse.ArgumentParser(
        description="Phase 0 gate: reinitialize schema twice and validate/seed twice"
    )
    parser.add_argument("--schema", type=Path, default=root / "contracts" / "schema.sql")
    parser.add_argument("--seeds", type=Path, default=root / "seeds")
    args = parser.parse_args(argv)
    try:
        with tempfile.TemporaryDirectory(prefix="local-accounting-phase0-") as tmp:
            summary = run_phase0_gate(
                args.schema.resolve(), args.seeds.resolve(), work_dir=Path(tmp)
            )
    except (AssertionError, OSError, sqlite3.Error, ValueError) as exc:
        print(f"PHASE 0 GATE: FAIL\n{exc}", file=sys.stderr)
        return 1
    print("PHASE 0 GATE: PASS")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
