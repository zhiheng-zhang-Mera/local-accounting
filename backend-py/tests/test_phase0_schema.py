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
            == "2"
        )
        assert conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'trigger' AND name NOT LIKE 'sqlite_%'"
        ).fetchone()[0] == 16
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


def test_annual_and_monthly_opening_records(seeded_db) -> None:
    seeded_db.execute(
        """
        INSERT INTO opening_balances (fiscal_year, account_code, aux_item_id, opening_cents)
        VALUES (2026, '1001', 0, 100000), (2027, '1001', 0, 250000)
        """
    )
    with pytest.raises(sqlite3.IntegrityError):
        seeded_db.execute(
            """
            INSERT INTO opening_balances (fiscal_year, account_code, aux_item_id, opening_cents)
            VALUES (2026, '1001', 0, 1)
            """
        )
    seeded_db.execute(
        """
        INSERT INTO monthly_opening_records
            (period, fiscal_year, account_code, aux_item_id, opening_cents)
        VALUES ('2026-03', 2026, '1001', 0, 123456)
        """
    )
    with pytest.raises(sqlite3.IntegrityError):
        seeded_db.execute(
            """
            INSERT INTO monthly_opening_records
                (period, fiscal_year, account_code, aux_item_id, opening_cents)
            VALUES ('2026-03', 2025, '1001', 0, 1)
            """
        )
    with pytest.raises(sqlite3.IntegrityError):
        seeded_db.execute(
            """
            INSERT INTO monthly_opening_records
                (period, fiscal_year, account_code, aux_item_id, opening_cents)
            VALUES ('2026-03', 2026, '1001', 0, 1)
            """
        )
    with pytest.raises(sqlite3.IntegrityError):
        seeded_db.execute(
            """
            INSERT INTO monthly_opening_records
                (period, fiscal_year, account_code, aux_item_id, opening_cents)
            VALUES ('2026-03', 2026, '999999', 0, 1)
            """
        )


def customer_id(conn: sqlite3.Connection, code: str = "C001") -> int:
    cursor = conn.execute(
        "INSERT INTO aux_items (aux_type, code, name) VALUES ('customer', ?, '测试客户公司')",
        (code,),
    )
    assert cursor.lastrowid is not None
    return int(cursor.lastrowid)


def totals_row(conn: sqlite3.Connection, cid: int) -> dict:
    return dict(
        conn.execute(
            "SELECT * FROM customer_company_totals WHERE customer_id = ?", (cid,)
        ).fetchone()
    )


def insert_trade(
    conn: sqlite3.Connection,
    cid: int,
    *,
    trade_type: str = "SELL",
    quantity: int = 10,
    price: int = 10_000,
    freight: int = 2_000,
    cost: int = 60_000,
    date: str = "2026-03-02",
) -> int:
    total = quantity * price
    profit = total - cost - freight if trade_type == "SELL" else 0
    cursor = conn.execute(
        """
        INSERT INTO customer_trades
            (customer_id, fiscal_year, period, trade_date, trade_type, product_name,
             quantity, unit_price_cents, total_amount_cents, freight_cents,
             cost_cents, profit_cents)
        VALUES (?, ?, ?, ?, ?, '测试产品', ?, ?, ?, ?, ?, ?)
        """,
        (
            cid,
            int(date[:4]),
            date[:7],
            date,
            trade_type,
            quantity,
            price,
            total,
            freight,
            cost,
            profit,
        ),
    )
    assert cursor.lastrowid is not None
    return int(cursor.lastrowid)


def insert_cash_flow(
    conn: sqlite3.Connection,
    cid: int,
    *,
    direction: str = "IN",
    amount: int = 40_000,
    date: str = "2026-03-10",
) -> int:
    cursor = conn.execute(
        """
        INSERT INTO customer_cash_flows
            (customer_id, fiscal_year, period, flow_date, direction, amount_cents)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (cid, int(date[:4]), date[:7], date, direction, amount),
    )
    assert cursor.lastrowid is not None
    return int(cursor.lastrowid)


def test_customer_ledger_triggers_maintain_continuous_totals(seeded_db) -> None:
    cid = customer_id(seeded_db)
    assert seeded_db.execute(
        "SELECT COUNT(*) FROM customer_companies WHERE aux_item_id = ?", (cid,)
    ).fetchone()[0] == 1
    assert totals_row(seeded_db, cid) == {
        **totals_row(seeded_db, cid),
        "continuous_total_cents": 0,
        "total_sales_cents": 0,
        "total_purchases_cents": 0,
        "total_freight_cents": 0,
        "total_cost_cents": 0,
        "total_profit_cents": 0,
        "total_cash_in_cents": 0,
        "total_cash_out_cents": 0,
        "receivable_cents": 0,
        "payable_cents": 0,
    }

    sell_id = insert_trade(seeded_db, cid)
    cash_in_id = insert_cash_flow(seeded_db, cid)
    totals = totals_row(seeded_db, cid)
    assert totals["continuous_total_cents"] == 100_000
    assert totals["total_sales_cents"] == 100_000
    assert totals["total_purchases_cents"] == 0
    assert totals["total_freight_cents"] == 2_000
    assert totals["total_cost_cents"] == 60_000
    assert totals["total_profit_cents"] == 38_000
    assert totals["total_cash_in_cents"] == 40_000
    assert totals["receivable_cents"] == 60_000
    assert totals["payable_cents"] == 0

    buy_id = insert_trade(
        seeded_db, cid, trade_type="BUY", quantity=5, price=3_000, freight=500, cost=0
    )
    cash_out_id = insert_cash_flow(seeded_db, cid, direction="OUT", amount=5_000)
    totals = totals_row(seeded_db, cid)
    assert totals["continuous_total_cents"] == 115_000
    assert totals["total_purchases_cents"] == 15_000
    assert totals["total_freight_cents"] == 2_500
    assert totals["total_profit_cents"] == 38_000
    assert totals["total_cash_out_cents"] == 5_000
    assert totals["payable_cents"] == 10_000

    # Updating a trade moves old deltas out and new deltas in.
    seeded_db.execute(
        """
        UPDATE customer_trades
        SET quantity = 12, total_amount_cents = 120000, freight_cents = 1000,
            profit_cents = 59000
        WHERE id = ?
        """,
        (sell_id,),
    )
    totals = totals_row(seeded_db, cid)
    assert totals["continuous_total_cents"] == 135_000
    assert totals["total_sales_cents"] == 120_000
    assert totals["total_freight_cents"] == 1_500
    assert totals["total_profit_cents"] == 59_000
    assert totals["receivable_cents"] == 80_000

    # Updating cash flow direction/amount reverses old cash deltas first.
    seeded_db.execute(
        "UPDATE customer_cash_flows SET direction = 'IN', amount_cents = 50000 WHERE id = ?",
        (cash_out_id,),
    )
    totals = totals_row(seeded_db, cid)
    assert totals["total_cash_in_cents"] == 90_000
    assert totals["total_cash_out_cents"] == 0
    assert totals["receivable_cents"] == 30_000
    assert totals["payable_cents"] == 15_000

    seeded_db.execute("DELETE FROM customer_trades WHERE id = ?", (buy_id,))
    totals = totals_row(seeded_db, cid)
    assert totals["continuous_total_cents"] == 120_000
    assert totals["total_purchases_cents"] == 0
    assert totals["payable_cents"] == 0  # all purchase payments were later reclassified as IN

    seeded_db.execute("DELETE FROM customer_cash_flows WHERE id = ?", (cash_in_id,))
    seeded_db.execute("DELETE FROM customer_cash_flows WHERE id = ?", (cash_out_id,))
    totals = totals_row(seeded_db, cid)
    assert totals["total_cash_in_cents"] == 0
    assert totals["total_cash_out_cents"] == 0
    assert totals["receivable_cents"] == 120_000
    assert totals["payable_cents"] == 0


def test_customer_trade_constraints_reject_bad_amounts(seeded_db) -> None:
    cid = customer_id(seeded_db, "C002")
    with pytest.raises(sqlite3.IntegrityError):
        seeded_db.execute(
            """
            INSERT INTO customer_trades
                (customer_id, fiscal_year, period, trade_date, trade_type, product_name,
                 quantity, unit_price_cents, total_amount_cents, freight_cents, cost_cents, profit_cents)
            VALUES (?, 2026, '2026-03', '2026-03-02', 'SELL', '错误总额', 2, 100, 201, 0, 0, 201)
            """,
            (cid,),
        )
    with pytest.raises(sqlite3.IntegrityError):
        seeded_db.execute(
            """
            INSERT INTO customer_trades
                (customer_id, fiscal_year, period, trade_date, trade_type, product_name,
                 quantity, unit_price_cents, total_amount_cents, freight_cents, cost_cents, profit_cents)
            VALUES (?, 2026, '2026-03', '2026-03-02', 'SELL', '错误利润', 2, 100, 200, 0, 0, 1)
            """,
            (cid,),
        )
    with pytest.raises(sqlite3.IntegrityError):
        seeded_db.execute(
            """
            INSERT INTO customer_trades
                (customer_id, fiscal_year, period, trade_date, trade_type, product_name,
                 quantity, unit_price_cents, total_amount_cents, freight_cents, cost_cents, profit_cents)
            VALUES (?, 2026, '2026-03', '2026-03-02', 'BUY', '买入不得有销售成本', 2, 100, 200, 0, 1, 0)
            """,
            (cid,),
        )
    with pytest.raises(sqlite3.IntegrityError):
        seeded_db.execute(
            """
            INSERT INTO customer_trades
                (customer_id, fiscal_year, period, trade_date, trade_type, product_name,
                 quantity, unit_price_cents, total_amount_cents, freight_cents, cost_cents, profit_cents)
            VALUES (999999, 2026, '2026-03', '2026-03-02', 'SELL', '不存在客户', 1, 100, 100, 0, 0, 100)
            """
        )
    assert totals_row(seeded_db, cid)["continuous_total_cents"] == 0
