from __future__ import annotations

import sqlite3

import pytest

from app.db.connection import connect, initialize_schema
from app.tools.validate_phase0 import EXPECTED_TABLES

NOW = "2026-01-02T03:04:05.000Z"


def new_draft(
    conn: sqlite3.Connection,
    *,
    period: str = "2026-01",
    voucher_no: int = 1,
    word: str = "记",
) -> int:
    cursor = conn.execute(
        """
        INSERT INTO vouchers (period, voucher_word, voucher_no, voucher_date, prepared_by)
        VALUES (?, ?, ?, ?, 'tester')
        """,
        (period, word, voucher_no, f"{period}-02"),
    )
    assert cursor.lastrowid is not None
    return int(cursor.lastrowid)


def add_line(
    conn: sqlite3.Connection,
    voucher_id: int,
    line_no: int,
    account_code: str,
    debit: int = 0,
    credit: int = 0,
) -> None:
    conn.execute(
        """
        INSERT INTO voucher_lines
            (voucher_id, line_no, summary, account_code, debit_cents, credit_cents)
        VALUES (?, ?, 'test line', ?, ?, ?)
        """,
        (voucher_id, line_no, account_code, debit, credit),
    )


def balanced_voucher(conn: sqlite3.Connection) -> int:
    voucher_id = new_draft(conn)
    add_line(conn, voucher_id, 1, "1001", debit=10_000)
    add_line(conn, voucher_id, 2, "3001", credit=10_000)
    return voucher_id


def audit(conn: sqlite3.Connection, voucher_id: int) -> None:
    conn.execute(
        """
        UPDATE vouchers
        SET status = 'AUDITED', audited_by = 'reviewer', audited_at = ?, updated_at = ?
        WHERE id = ?
        """,
        (NOW, NOW, voucher_id),
    )


def post(conn: sqlite3.Connection, voucher_id: int) -> None:
    conn.execute(
        """
        UPDATE vouchers
        SET status = 'POSTED', posted_at = ?, updated_at = ?
        WHERE id = ?
        """,
        (NOW, NOW, voucher_id),
    )


def test_schema_reinitializes_and_enables_safety_pragmas(db_path) -> None:
    conn = connect(db_path)
    try:
        initialize_schema(conn)
        initialize_schema(conn)
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        assert tables == EXPECTED_TABLES
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert (
            conn.execute(
                "SELECT value FROM schema_meta WHERE key = 'schema_version'"
            ).fetchone()[0]
            == "1"
        )
        assert conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 0
    finally:
        conn.close()


def test_line_constraints_and_strict_integer_amounts(seeded_db) -> None:
    voucher_id = new_draft(seeded_db, voucher_no=1)

    with pytest.raises(sqlite3.IntegrityError):
        add_line(seeded_db, voucher_id, 1, "1001", debit=100, credit=100)
    with pytest.raises(sqlite3.IntegrityError):
        add_line(seeded_db, voucher_id, 1, "1001", debit=0, credit=0)
    with pytest.raises(sqlite3.IntegrityError, match="cannot store REAL value in INTEGER column"):
        add_line(seeded_db, voucher_id, 1, "1001", debit=10.5)

    add_line(seeded_db, voucher_id, 1, "1001", debit=100)
    with pytest.raises(sqlite3.IntegrityError):
        add_line(seeded_db, voucher_id, 2, "1002", credit=100)  # parent account, not a leaf
    with pytest.raises(sqlite3.IntegrityError):
        add_line(seeded_db, voucher_id, 2, "540302", credit=100)  # inactive historical account
    add_line(seeded_db, voucher_id, 2, "3001", credit=100)
    assert seeded_db.execute(
        "SELECT COUNT(*) FROM voucher_lines WHERE voucher_id = ?", (voucher_id,)
    ).fetchone()[0] == 2


def test_audit_requires_balanced_lines_and_locks_line_editing(seeded_db) -> None:
    voucher_id = new_draft(seeded_db, voucher_no=1)
    add_line(seeded_db, voucher_id, 1, "1001", debit=10_000)
    add_line(seeded_db, voucher_id, 2, "3001", credit=9_999)

    with pytest.raises(sqlite3.IntegrityError, match="totals must match"):
        audit(seeded_db, voucher_id)
    assert seeded_db.execute(
        "SELECT status FROM vouchers WHERE id = ?", (voucher_id,)
    ).fetchone()[0] == "DRAFT"

    seeded_db.execute(
        "UPDATE voucher_lines SET credit_cents = 10000 WHERE voucher_id = ? AND line_no = 2",
        (voucher_id,),
    )
    audit(seeded_db, voucher_id)

    with pytest.raises(sqlite3.IntegrityError, match="line update requires"):
        seeded_db.execute(
            "UPDATE voucher_lines SET summary = 'changed' WHERE voucher_id = ? AND line_no = 1",
            (voucher_id,),
        )
    with pytest.raises(sqlite3.IntegrityError, match="line deletion requires"):
        seeded_db.execute(
            "DELETE FROM voucher_lines WHERE voucher_id = ? AND line_no = 1", (voucher_id,)
        )
    with pytest.raises(sqlite3.IntegrityError, match="state transition"):
        seeded_db.execute(
            "UPDATE vouchers SET prepared_by = 'other' WHERE id = ?", (voucher_id,)
        )


def test_three_state_machine_and_posted_immutability(seeded_db) -> None:
    voucher_id = balanced_voucher(seeded_db)
    with pytest.raises(sqlite3.IntegrityError):
        post(seeded_db, voucher_id)  # DRAFT cannot jump directly to POSTED

    audit(seeded_db, voucher_id)
    seeded_db.execute(
        """
        UPDATE vouchers
        SET status = 'DRAFT', audited_by = NULL, audited_at = NULL, updated_at = ?
        WHERE id = ?
        """,
        (NOW, voucher_id),
    )
    seeded_db.execute(
        "UPDATE voucher_lines SET summary = 'edited while draft' WHERE voucher_id = ? AND line_no = 1",
        (voucher_id,),
    )
    audit(seeded_db, voucher_id)
    post(seeded_db, voucher_id)

    with pytest.raises(sqlite3.IntegrityError):
        seeded_db.execute(
            """
            UPDATE vouchers
            SET status = 'AUDITED', posted_at = NULL, audited_by = 'x'
            WHERE id = ?
            """,
            (voucher_id,),
        )
    with pytest.raises(sqlite3.IntegrityError):
        seeded_db.execute("DELETE FROM vouchers WHERE id = ?", (voucher_id,))
    with pytest.raises(sqlite3.IntegrityError):
        add_line(seeded_db, voucher_id, 3, "1001", debit=1)


def test_draft_delete_cascades_and_audit_insert_is_forbidden(seeded_db) -> None:
    voucher_id = balanced_voucher(seeded_db)
    assert seeded_db.execute(
        "SELECT COUNT(*) FROM voucher_lines WHERE voucher_id = ?", (voucher_id,)
    ).fetchone()[0] == 2
    seeded_db.execute("DELETE FROM vouchers WHERE id = ?", (voucher_id,))
    assert seeded_db.execute(
        "SELECT COUNT(*) FROM voucher_lines WHERE voucher_id = ?", (voucher_id,)
    ).fetchone()[0] == 0

    with pytest.raises(sqlite3.IntegrityError, match="start as draft"):
        seeded_db.execute(
            """
            INSERT INTO vouchers
                (period, voucher_word, voucher_no, voucher_date, status, audited_by, audited_at)
            VALUES ('2026-01', '记', 9, '2026-01-02', 'AUDITED', 'a', ?)
            """,
            (NOW,),
        )


def test_closed_period_requires_posted_vouchers_and_locks_current_and_prior(seeded_db) -> None:
    seeded_db.execute("INSERT INTO accounting_periods (period) VALUES ('2026-01')")
    draft_id = balanced_voucher(seeded_db)
    with pytest.raises(sqlite3.IntegrityError, match="unposted vouchers"):
        seeded_db.execute(
            "UPDATE accounting_periods SET is_closed = 1, closed_at = ? WHERE period = '2026-01'",
            (NOW,),
        )

    audit(seeded_db, draft_id)
    post(seeded_db, draft_id)
    seeded_db.execute(
        "UPDATE accounting_periods SET is_closed = 1, closed_at = ? WHERE period = '2026-01'",
        (NOW,),
    )

    with pytest.raises(sqlite3.IntegrityError, match="open period"):
        new_draft(seeded_db, voucher_no=2)
    with pytest.raises(sqlite3.IntegrityError, match="open period"):
        new_draft(seeded_db, period="2025-12", voucher_no=1)

    # A later period remains open; reverse-order reopen is covered by the trigger.
    seeded_db.execute("INSERT INTO accounting_periods (period) VALUES ('2026-02')")
    later_id = new_draft(seeded_db, period="2026-02", voucher_no=1)
    add_line(seeded_db, later_id, 1, "1001", debit=500)
    add_line(seeded_db, later_id, 2, "3001", credit=500)
    audit(seeded_db, later_id)
    post(seeded_db, later_id)
    seeded_db.execute(
        "UPDATE accounting_periods SET is_closed = 1, closed_at = ? WHERE period = '2026-02'",
        (NOW,),
    )
    with pytest.raises(sqlite3.IntegrityError, match="latest closed period"):
        seeded_db.execute(
            "UPDATE accounting_periods SET is_closed = 0, closed_at = NULL WHERE period = '2026-01'"
        )
    seeded_db.execute(
        "UPDATE accounting_periods SET is_closed = 0, closed_at = NULL WHERE period = '2026-02'"
    )
    seeded_db.execute(
        "UPDATE accounting_periods SET is_closed = 0, closed_at = NULL WHERE period = '2026-01'"
    )
    assert seeded_db.execute(
        "SELECT COUNT(*) FROM accounting_periods WHERE is_closed = 1"
    ).fetchone()[0] == 0
