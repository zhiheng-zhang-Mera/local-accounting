from __future__ import annotations

import copy
import sqlite3

import pytest

from app.db.seed import (
    OFFICIAL_ROOT_ACCOUNTS,
    load_seed_bundle,
    seed_ledger,
    validate_accounts,
)
from app.domain.accounting_engine.formulas import (
    FormulaSyntaxError,
    parse_formula,
    referenced_calls,
)


def test_seed_bundle_contents_and_account_tree(seeded_db: sqlite3.Connection, repo) -> None:
    bundle = load_seed_bundle()
    assert len(bundle.accounts) == 250
    assert sum(account["is_leaf"] for account in bundle.accounts) == 212
    assert {
        account["code"]: account["name"]
        for account in bundle.accounts
        if account["parent_code"] is None
    } == OFFICIAL_ROOT_ACCOUNTS
    assert len(bundle.cash_flow_items) == 16
    assert {
        item["category"]: sum(1 for row in bundle.cash_flow_items if row["category"] == item["category"])
        for item in bundle.cash_flow_items
    } == {"OPERATING": 6, "INVESTING": 5, "FINANCING": 5}

    # The schema has a recursive multi-level tree, not only flat first-level accounts.
    assert seeded_db.execute(
        "SELECT COUNT(*) FROM accounts WHERE parent_code IS NOT NULL"
    ).fetchone()[0] == 250 - 66
    assert seeded_db.execute(
        "SELECT COUNT(*) FROM accounts WHERE LENGTH(code) >= 8"
    ).fetchone()[0] > 0
    assert seeded_db.execute(
        """
        SELECT COUNT(*) FROM accounts child
        LEFT JOIN accounts parent ON parent.code = child.parent_code
        WHERE child.parent_code IS NOT NULL AND parent.code IS NULL
        """
    ).fetchone()[0] == 0
    assert seeded_db.execute("PRAGMA foreign_key_check").fetchall() == []

    third_level = seeded_db.execute(
        "SELECT name, direction, parent_code FROM accounts WHERE code = '22210101'"
    ).fetchone()
    assert dict(third_level) == {
        "name": "进项税额",
        "direction": 1,
        "parent_code": "222101",
    }
    assert seeded_db.execute(
        "SELECT is_active FROM accounts WHERE code = '540302'"
    ).fetchone()[0] == 0
    assert seeded_db.execute(
        "SELECT name, is_leaf FROM accounts WHERE code = '5403'"
    ).fetchone()["name"] == "税金及附加"
    assert seeded_db.execute(
        "SELECT is_leaf FROM accounts WHERE code = '5403'"
    ).fetchone()[0] == 0
    assert seeded_db.execute(
        "SELECT COUNT(*) FROM accounts WHERE parent_code = '5403' AND is_leaf = 1"
    ).fetchone()[0] == 15
    assert seeded_db.execute(
        "SELECT direction FROM accounts WHERE code = '1602'"
    ).fetchone()[0] == -1

    assert repo.joinpath("seeds", "report_formulas.json").is_file()
    assert bundle.report_formulas["reports"][0]["rows"][0]["formula"].startswith("acct(")


def test_seed_is_idempotent_and_does_not_overwrite_runtime_edits(
    seeded_db: sqlite3.Connection,
) -> None:
    seeded_db.execute("UPDATE accounts SET name = '企业自定义现金名称' WHERE code = '1001'")
    seed_ledger(seeded_db)
    seed_ledger(seeded_db)
    assert seeded_db.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 250
    assert seeded_db.execute("SELECT COUNT(*) FROM cash_flow_items").fetchone()[0] == 16
    assert seeded_db.execute("SELECT name FROM accounts WHERE code = '1001'").fetchone()[0] == "企业自定义现金名称"


def test_validator_reports_orphans_cycles_and_leaf_mismatch() -> None:
    bundle = load_seed_bundle()
    orphaned = copy.deepcopy(list(bundle.accounts))
    orphan = next(account for account in orphaned if account["code"] == "22210101")
    orphan["parent_code"] = "999999"
    errors = validate_accounts(orphaned)
    assert any("does not exist" in error and "22210101" in error for error in errors)

    cyclic = copy.deepcopy(list(bundle.accounts))
    parent = next(account for account in cyclic if account["code"] == "1002")
    parent["parent_code"] = "100201"
    errors = validate_accounts(cyclic)
    assert any("cycle" in error for error in errors)

    bad_leaf = copy.deepcopy(list(bundle.accounts))
    parent = next(account for account in bad_leaf if account["code"] == "1002")
    parent["is_leaf"] = True
    errors = validate_accounts(bad_leaf)
    assert any("disagrees with child count" in error for error in errors)

def test_formula_seed_parses_and_all_references_are_consistent() -> None:
    bundle = load_seed_bundle()
    reports = {report["id"]: report for report in bundle.report_formulas["reports"]}
    assert {key: len(report["rows"]) for key, report in reports.items()} == {
        "balance_sheet": 53,
        "income_statement": 32,
        "cash_flow_statement": 22,
    }
    report = reports["balance_sheet"]
    assert report["columns"] == [
        {"key": "closing", "heading": "期末余额"},
        {"key": "opening", "heading": "年初余额"},
    ]
    assert reports["cash_flow_statement"]["rows"][-1]["line_no"] == "22"
    assert 'debit_side("1122")' in reports["balance_sheet"]["rows"][3]["formula"]
    assert 'credit_side("2203")' in reports["balance_sheet"]["rows"][33]["formula"]
    hidden = reports["income_statement"]["checks"][0]
    assert hidden["code"] == "net_profit_matches_current_year_profit"
    assert hidden["default_visible"] is False
    assert all(
        check["default_visible"] is True
        for report_id, report_obj in reports.items()
        if report_id != "income_statement"
        for check in report_obj["checks"]
    )
    for report_obj in reports.values():
        for row in report_obj["rows"]:
            tree = parse_formula(row["formula"])
            assert tree is not None
        for check in report_obj["checks"]:
            calls = list(referenced_calls(parse_formula(check["formula"])))
            assert calls or check["formula"].strip().isdigit()


def test_formula_parser_rejects_unsafe_or_invalid_syntax() -> None:
    for invalid in (
        "",
        "acct(__import__('os'))",
        "acct(\"1001\"",
        "acct(\"1001\") + ",
        "acct(\"1001\"); DROP TABLE accounts",
    ):
        with pytest.raises(FormulaSyntaxError):
            parse_formula(invalid)
    # The grammar takes one argument and rejects a trailing comma.
    with pytest.raises(FormulaSyntaxError):
        parse_formula('-cf("03",)')
