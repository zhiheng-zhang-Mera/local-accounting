from __future__ import annotations

import io
import json
from decimal import Decimal
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from app.domain.accounting_engine.engine import (
    AccountingError,
    account_tree,
    balance_side,
    cash_leaf_codes,
    natural_from_raw,
    opening_raw,
    period_range,
    period_end,
    split_raw,
    validate_period,
)
from app.domain.accounting_engine.formulas import (
    BinaryOp,
    Call,
    IntLiteral,
    StringLiteral,
    UnaryOp,
    parse_formula,
)
from app.services.accounting import account_infos, aux_item_map, one, rows
from app.services.ledger_manager import utc_now


def _previous_period(period: str) -> str:
    current_serial = int(period[:4]) * 12 + int(period[5:7]) - 1
    serial = current_serial - 1
    if serial <= 0:
        return "0000-01"
    return f"{serial // 12:04d}-{serial % 12 + 1:02d}"


def _annual_opening_by_key(conn, fiscal_year: int) -> dict[tuple[str, int], int]:
    result: dict[tuple[str, int], int] = {}
    for row in rows(
        conn,
        """
        SELECT ob.account_code, ob.aux_item_id, ob.opening_cents, a.direction
        FROM opening_balances ob JOIN accounts a ON a.code = ob.account_code
        WHERE ob.fiscal_year = ?
        """,
        (fiscal_year,),
    ):
        result[(row["account_code"], int(row["aux_item_id"]))] = opening_raw(
            int(row["opening_cents"]), int(row["direction"])
        )
    return result


def _annual_opening_by_account(conn, fiscal_year: int) -> dict[str, int]:
    result: dict[str, int] = {}
    for (code, _aux_id), raw in _annual_opening_by_key(conn, fiscal_year).items():
        result[code] = result.get(code, 0) + raw
    return result


def _movement_by_key(
    conn,
    start_period: str,
    end_period: str,
    *,
    exclude_pnl_carry_forward: bool = False,
    aux_type: str | None = None,
    account_code: str | None = None,
) -> dict[tuple[str, int], int]:
    if start_period > end_period:
        return {}
    sql = """
        SELECT vl.account_code, COALESCE(vl.aux_item_id, 0) AS aux_item_id,
               SUM(vl.debit_cents - vl.credit_cents) AS raw
        FROM voucher_lines vl
        JOIN vouchers v ON v.id = vl.voucher_id
        JOIN accounts a ON a.code = vl.account_code
        WHERE v.status = 'POSTED' AND v.period >= ? AND v.period <= ?
    """
    params: list[Any] = [start_period, end_period]
    if exclude_pnl_carry_forward:
        sql += " AND NOT (a.category = 'PROFIT_LOSS' AND v.source = 'PROFIT_CARRY_FORWARD')"
    if aux_type:
        sql += " AND vl.aux_item_id IN (SELECT id FROM aux_items WHERE aux_type = ?)"
        params.append(aux_type)
    if account_code:
        sql += " AND vl.account_code = ?"
        params.append(account_code)
    sql += " GROUP BY vl.account_code, COALESCE(vl.aux_item_id, 0)"
    return {
        (row["account_code"], int(row["aux_item_id"])): int(row["raw"])
        for row in rows(conn, sql, tuple(params))
    }


def _movement_by_account(conn, start_period: str, end_period: str) -> dict[str, int]:
    result: dict[str, int] = {}
    for (code, _aux_id), raw in _movement_by_key(conn, start_period, end_period).items():
        result[code] = result.get(code, 0) + raw
    return result


def _opening_and_period_raw(conn, period: str, start_period: str | None = None, end_period: str | None = None):
    fiscal_year = int(period[:4])
    fy_start = f"{fiscal_year}-01"
    if start_period is None:
        start_period = period
    if end_period is None:
        end_period = period
    opening_map = _annual_opening_by_key(conn, fiscal_year)
    prior_start = fy_start
    prior_end = _previous_period(start_period)
    if prior_end >= prior_start:
        for key, raw in _movement_by_key(conn, prior_start, prior_end).items():
            opening_map[key] = opening_map.get(key, 0) + raw
    period_map = _movement_by_key(conn, start_period, end_period)
    return opening_map, period_map


def _combined_by_account(opening_map: dict[tuple[str, int], int], period_map: dict[tuple[str, int], int] | None = None):
    opening: dict[str, int] = {}
    for (code, _aux), raw in opening_map.items():
        opening[code] = opening.get(code, 0) + raw
    movement: dict[str, int] = {}
    if period_map:
        for (code, _aux), raw in period_map.items():
            movement[code] = movement.get(code, 0) + raw
    return opening, movement


def _paged(items: list[Any], page: int, page_size: int) -> dict[str, Any]:
    total = len(items)
    offset = (page - 1) * page_size
    return {"items": items[offset : offset + page_size], "total": total, "page": page, "page_size": page_size}


def account_balances(
    conn,
    period: str,
    *,
    include_zero: bool = False,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    validate_period(period)
    accounts = account_infos(conn)
    opening_map, period_map = _opening_and_period_raw(conn, period)
    opening, movement = _combined_by_account(opening_map, period_map)
    result = []
    for account in accounts:
        if not account.is_leaf:
            continue
        opening_raw_value = opening.get(account.code, 0)
        period_raw = movement.get(account.code, 0)
        closing_raw = opening_raw_value + period_raw
        if not include_zero and opening_raw_value == 0 and period_raw == 0:
            continue
        od, oc = split_raw(opening_raw_value)
        pd, pc = split_raw(period_raw)
        cd, cc = split_raw(closing_raw)
        result.append(
            {
                "account_code": account.code,
                "account_name": account.name,
                "category": account.category,
                "direction": account.direction,
                "opening_debit_cents": od,
                "opening_credit_cents": oc,
                "period_debit_cents": pd,
                "period_credit_cents": pc,
                "closing_debit_cents": cd,
                "closing_credit_cents": cc,
            }
        )
    # Trial balance order: assets, liabilities, equity, cost, profit/loss is already
    # encoded in the account code ranges; rows are emitted by code.
    return _paged(result, page, page_size)


def general_ledger(conn, account_code: str, from_period: str, to_period: str) -> dict[str, Any]:
    accounts = {item.code: item for item in account_infos(conn)}
    account = accounts.get(account_code)
    if account is None:
        raise AccountingError("ACCOUNT_NOT_FOUND", f"科目 {account_code} 不存在", status_code=404)
    _, leaf_map = account_tree(accounts.values())
    leaves = set(leaf_map.get(account_code, []))
    months = period_range(from_period, to_period)
    items = []
    for month in months:
        opening_map, movement_map = _opening_and_period_raw(conn, month)
        opening_raw_value = sum(raw for (code, _aux), raw in opening_map.items() if code in leaves)
        period_raw = sum(raw for (code, _aux), raw in movement_map.items() if code in leaves)
        closing_raw = opening_raw_value + period_raw
        od, oc = split_raw(opening_raw_value)
        pd, pc = split_raw(period_raw)
        cd, cc = split_raw(closing_raw)
        items.append(
            {
                "period": month,
                "opening_debit_cents": od,
                "opening_credit_cents": oc,
                "period_debit_cents": pd,
                "period_credit_cents": pc,
                "closing_debit_cents": cd,
                "closing_credit_cents": cc,
            }
        )
    return {"account_code": account.code, "account_name": account.name, "direction": account.direction, "items": items}


def _ledger_entry(row: dict[str, Any], running_balance_cents: int | None = None) -> dict[str, Any]:
    return {
        "voucher_id": row["voucher_id"],
        "voucher_date": row["voucher_date"],
        "period": row["period"],
        "voucher_word": row["voucher_word"],
        "voucher_no": row["voucher_no"],
        "line_no": row["line_no"],
        "summary": row["summary"],
        "account_code": row["account_code"],
        "account_name": row["account_name"],
        "aux_item_id": row["aux_item_id"],
        "aux_item_name": row["aux_item_name"],
        "cash_flow_code": row["cash_flow_code"],
        "debit_cents": row["debit_cents"],
        "credit_cents": row["credit_cents"],
        "running_balance_cents": running_balance_cents,
    }


_ENTRY_SELECT = """
    SELECT v.id AS voucher_id, v.voucher_date, v.period, v.voucher_word, v.voucher_no,
           vl.line_no, vl.summary, vl.account_code, a.name AS account_name,
           vl.aux_item_id, ai.name AS aux_item_name, vl.cash_flow_code,
           vl.debit_cents, vl.credit_cents
    FROM voucher_lines vl
    JOIN vouchers v ON v.id = vl.voucher_id
    JOIN accounts a ON a.code = vl.account_code
    LEFT JOIN aux_items ai ON ai.id = vl.aux_item_id
"""


def detail_ledger(
    conn,
    account_code: str,
    period: str,
    *,
    aux_item_id: int | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    validate_period(period)
    accounts = {item.code: item for item in account_infos(conn)}
    account = accounts.get(account_code)
    if account is None:
        raise AccountingError("ACCOUNT_NOT_FOUND", f"科目 {account_code} 不存在", status_code=404)
    _, leaf_map = account_tree(accounts.values())
    leaves = set(leaf_map.get(account_code, []))
    opening_map, movement_map = _opening_and_period_raw(conn, period)
    opening_raw_value = sum(
        raw for (code, aux), raw in opening_map.items() if code in leaves and (aux_item_id is None or aux == aux_item_id)
    )
    period_debit = 0
    period_credit = 0
    all_entries = []
    if leaves:
        placeholders = ",".join("?" for _ in leaves)
        params: list[Any] = [period, *sorted(leaves)]
        sql = (
            _ENTRY_SELECT
            + f" WHERE v.status = 'POSTED' AND v.period = ? AND vl.account_code IN ({placeholders})"
        )
        if aux_item_id is not None:
            sql += " AND vl.aux_item_id = ?"
            params.append(aux_item_id)
        sql += " ORDER BY v.voucher_date, v.voucher_word, v.voucher_no, vl.line_no, vl.id"
        all_entries = rows(conn, sql, tuple(params))
    running_raw = opening_raw_value
    for entry in all_entries:
        period_debit += int(entry["debit_cents"])
        period_credit += int(entry["credit_cents"])
    total = len(all_entries)
    start = (page - 1) * page_size
    page_rows = all_entries[start : start + page_size]
    # Running balance must include earlier pages before emitting this page.
    for entry in all_entries[:start]:
        running_raw += int(entry["debit_cents"]) - int(entry["credit_cents"])
    items = []
    for entry in page_rows:
        running_raw += int(entry["debit_cents"]) - int(entry["credit_cents"])
        items.append(_ledger_entry(entry, natural_from_raw(running_raw, account.direction)))
    closing_raw = opening_raw_value + sum(
        int(entry["debit_cents"]) - int(entry["credit_cents"]) for entry in all_entries
    )
    aux_item = None
    if aux_item_id is not None:
        aux_item = one(conn, "SELECT id, aux_type, code, name, is_active FROM aux_items WHERE id = ?", (aux_item_id,))
        if aux_item is None:
            raise AccountingError("AUX_NOT_FOUND", f"辅助核算项 {aux_item_id} 不存在", status_code=404)
        aux_item["is_active"] = bool(aux_item["is_active"])
    return {
        "account_code": account.code,
        "account_name": account.name,
        "direction": account.direction,
        "period": period,
        "opening_balance_cents": abs(opening_raw_value),
        "opening_balance_side": balance_side(opening_raw_value),
        "period_debit_cents": period_debit,
        "period_credit_cents": period_credit,
        "closing_balance_cents": abs(closing_raw),
        "closing_balance_side": balance_side(closing_raw),
        "aux_item": aux_item,
        "entries": {"items": items, "total": total, "page": page, "page_size": page_size},
    }


def journal(conn, period: str, *, page: int = 1, page_size: int = 50) -> dict[str, Any]:
    validate_period(period)
    sql = _ENTRY_SELECT + " WHERE v.status = 'POSTED' AND v.period = ? ORDER BY v.voucher_date, v.voucher_word, v.voucher_no, vl.line_no, vl.id"
    all_rows = rows(conn, sql, (period,))
    paged = _paged([_ledger_entry(row) for row in all_rows], page, page_size)
    return paged


def aux_balances(
    conn,
    period: str,
    *,
    aux_type: str | None = None,
    account_code: str | None = None,
    include_zero: bool = False,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    validate_period(period)
    accounts = {item.code: item for item in account_infos(conn)}
    _, leaf_map = account_tree(accounts.values())
    allowed_leaves = set(leaf_map.get(account_code, [])) if account_code else None
    opening_map, period_map = _opening_and_period_raw(conn, period)
    aux_map = aux_item_map(conn)
    keys = set(opening_map) | set(period_map)
    items = []
    for code, aux_id in sorted(keys):
        if aux_id == 0:
            continue
        account = accounts.get(code)
        aux = aux_map.get(aux_id)
        if account is None or aux is None:
            continue
        if aux_type and aux["aux_type"] != aux_type:
            continue
        if allowed_leaves is not None and code not in allowed_leaves:
            continue
        opening_raw_value = opening_map.get((code, aux_id), 0)
        period_raw = period_map.get((code, aux_id), 0)
        closing_raw = opening_raw_value + period_raw
        if not include_zero and opening_raw_value == 0 and period_raw == 0:
            continue
        od, oc = split_raw(opening_raw_value)
        pd, pc = split_raw(period_raw)
        cd, cc = split_raw(closing_raw)
        items.append(
            {
                "account_code": code,
                "account_name": account.name,
                "category": account.category,
                "direction": account.direction,
                "opening_debit_cents": od,
                "opening_credit_cents": oc,
                "period_debit_cents": pd,
                "period_credit_cents": pc,
                "closing_debit_cents": cd,
                "closing_credit_cents": cc,
                "aux_type": aux["aux_type"],
                "aux_item_id": aux_id,
                "aux_item_code": aux["code"],
                "aux_item_name": aux["name"],
            }
        )
    return _paged(items, page, page_size)


def _eval_ast(node, call_resolver) -> int:
    if isinstance(node, IntLiteral):
        return node.value
    if isinstance(node, StringLiteral):
        return node.value  # type: ignore[return-value]
    if isinstance(node, Call):
        args = [_eval_ast(arg, call_resolver) for arg in node.args]
        return call_resolver(node.name, args)
    if isinstance(node, UnaryOp):
        value = _eval_ast(node.operand, call_resolver)
        return value if node.op == "+" else -value
    if isinstance(node, BinaryOp):
        left = _eval_ast(node.left, call_resolver)
        right = _eval_ast(node.right, call_resolver)
        if node.op == "+":
            return left + right
        if node.op == "-":
            return left - right
        if node.op == "*":
            return left * right
        if node.op == "/":
            if right == 0 or left % right != 0:
                raise AccountingError("FORMULA_DIVISION", "报表公式除法必须整除")
            return left // right
    raise AccountingError("FORMULA_UNSUPPORTED", "不支持的报表公式节点")


class _ReportContext:
    def __init__(self, conn, period: str):
        self.conn = conn
        self.period = period
        self.fiscal_year = int(period[:4])
        self.fy_start = f"{self.fiscal_year}-01"
        self.accounts_list = account_infos(conn)
        self.accounts, self.leaf_map = account_tree(self.accounts_list)
        self.cash_leaves = cash_leaf_codes(self.accounts_list)
        self._cache: dict[tuple[str, str], dict[tuple[str, int], int]] = {}

    def movement(self, start: str, end: str, exclude_carry: bool = False) -> dict[tuple[str, int], int]:
        key = (f"{start}|{end}|{int(exclude_carry)}", "")
        if key not in self._cache:
            self._cache[key] = _movement_by_key(self.conn, start, end, exclude_pnl_carry_forward=exclude_carry)
        return self._cache[key]

    def opening(self) -> dict[tuple[str, int], int]:
        return _annual_opening_by_key(self.conn, self.fiscal_year)

    def acct(self, report_id: str, column: str, code: str) -> int:
        account = self.accounts.get(code)
        if account is None:
            return 0
        leaves = set(self.leaf_map.get(code, []))
        if report_id == "balance_sheet":
            if column == "opening":
                raw_by_key = self.opening()
            else:
                raw_by_key = dict(self.opening())
                for key, raw in self.movement(self.fy_start, self.period).items():
                    raw_by_key[key] = raw_by_key.get(key, 0) + raw
        else:
            start = self.fy_start if column == "ytd" else self.period
            raw_by_key = self.movement(start, self.period, exclude_carry=report_id == "income_statement")
        raw = sum(value for (leaf, _aux), value in raw_by_key.items() if leaf in leaves)
        return raw * account.direction

    def side(self, report_id: str, column: str, code: str, side: str) -> int:
        account = self.accounts.get(code)
        if account is None:
            return 0
        leaves = set(self.leaf_map.get(code, []))
        raw_by_key: dict[tuple[str, int], int]
        if column == "opening":
            raw_by_key = dict(self.opening())
        else:
            raw_by_key = dict(self.opening())
            for key, raw in self.movement(self.fy_start, self.period).items():
                raw_by_key[key] = raw_by_key.get(key, 0) + raw
        total = 0
        for (leaf, _aux), raw in raw_by_key.items():
            if leaf not in leaves:
                continue
            if side == "debit" and raw > 0:
                total += raw
            elif side == "credit" and raw < 0:
                total += -raw
        return total

    def cf(self, column: str, code: str) -> int:
        if not self.cash_leaves:
            return 0
        start = self.fy_start if column == "ytd" else self.period
        placeholders = ",".join("?" for _ in self.cash_leaves)
        row = one(
            self.conn,
            f"""
            SELECT COALESCE(SUM(vl.debit_cents - vl.credit_cents), 0) AS raw
            FROM voucher_lines vl JOIN vouchers v ON v.id = vl.voucher_id
            WHERE v.status = 'POSTED' AND v.period >= ? AND v.period <= ?
              AND vl.cash_flow_code = ? AND vl.account_code IN ({placeholders})
            """,
            tuple([start, self.period, code, *sorted(self.cash_leaves)]),
        )
        return int(row["raw"]) if row else 0

    def pnl_profit(self, column: str) -> int:
        """Net profit not yet carried to 3103. After carry-forward P&L nets to zero."""
        if column != "closing":
            return 0
        pnl_leaves = {
            leaf
            for code, account in self.accounts.items()
            if account.category == "PROFIT_LOSS"
            for leaf in self.leaf_map.get(code, [])
        }
        raw = sum(
            value
            for (leaf, _aux), value in self.movement(self.fy_start, self.period).items()
            if leaf in pnl_leaves
        )
        return -raw

    def cash_balance(self, column: str, opening_side: bool) -> int:
        fy = self.fiscal_year
        opening_by_key = _annual_opening_by_key(self.conn, fy)
        cash_opening = sum(raw for (code, _aux), raw in opening_by_key.items() if code in self.cash_leaves)
        if opening_side and column == "ytd":
            return cash_opening
        start = self.period if opening_side else self.period
        end = _previous_period(self.period) if opening_side else self.period
        if column == "ytd":
            start = self.fy_start
        movement = 0
        if start <= end:
            for (code, _aux), raw in self.movement(start, end).items():
                if code in self.cash_leaves:
                    movement += raw
        return cash_opening + movement


def _load_formula_document():
    from app.config import repo_root

    return json.loads((repo_root() / "seeds" / "report_formulas.json").read_text(encoding="utf-8"))


_FORMULA_DOCUMENT: dict[str, Any] | None = None


def _formula_document() -> dict[str, Any]:
    global _FORMULA_DOCUMENT
    if _FORMULA_DOCUMENT is None:
        _FORMULA_DOCUMENT = _load_formula_document()
    return _FORMULA_DOCUMENT


def get_report(conn, report_id: str, period: str) -> dict[str, Any]:
    validate_period(period)
    doc = _formula_document()
    report = next((item for item in doc["reports"] if item["id"] == report_id), None)
    if report is None:
        raise AccountingError("REPORT_NOT_FOUND", f"报表 {report_id} 不存在", status_code=404)
    ctx = _ReportContext(conn, period)
    columns = report["columns"]
    values: dict[str, dict[str, int]] = {columns[0]["key"]: {}, columns[1]["key"]: {}}
    row_results: list[dict[str, Any]] = []

    def make_resolver(column_key: str, line_values: dict[str, int]):
        def resolve(name: str, args: list[Any]):
            if name == "acct":
                return ctx.acct(report_id, column_key, str(args[0]))
            if name == "debit_side":
                return ctx.side(report_id, column_key, str(args[0]), "debit")
            if name == "credit_side":
                return ctx.side(report_id, column_key, str(args[0]), "credit")
            if name == "line":
                return line_values.get(str(args[0]), 0)
            if name == "cf":
                return ctx.cf(column_key, str(args[0]))
            if name == "cash_opening":
                return ctx.cash_balance(column_key, True)
            if name == "cash_closing":
                return ctx.cash_balance(column_key, False)
            if name == "pnl_profit":
                return ctx.pnl_profit(column_key)
            raise AccountingError("FORMULA_FUNCTION_UNKNOWN", f"未知报表函数 {name}")

        return resolve

    for row in report["rows"]:
        row_values = {}
        for column in columns:
            key = column["key"]
            tree = parse_formula(row["formula"])
            value = _eval_ast(tree, make_resolver(key, values[key]))
            values[key][row["line_no"]] = int(value)
            row_values[key] = int(value)
        row_results.append(
            {
                "line_no": row["line_no"],
                "label": row["label"],
                "kind": row["kind"],
                "side": row.get("side"),
                "section": row.get("section"),
                "primary_cents": row_values[columns[0]["key"]],
                "secondary_cents": row_values[columns[1]["key"]],
            }
        )
    checks: list[dict[str, Any]] = []
    for check in report["checks"]:
        for index, column in enumerate(columns):
            key = column["key"]
            tree = parse_formula(check["formula"])
            difference = int(_eval_ast(tree, make_resolver(key, values[key])))
            checks.append(
                {
                    "code": check["code"],
                    "label": check["label"],
                    "column": "primary" if index == 0 else "secondary",
                    "passed": difference == 0,
                    "difference_cents": difference,
                    "default_visible": bool(check.get("default_visible", True)),
                }
            )
    return {
        "report": report_id,
        "title": report["title"],
        "form_code": report["form_code"],
        "period": period,
        "currency": "CNY",
        "unit": "cent",
        "primary_heading": columns[0]["heading"],
        "secondary_heading": columns[1]["heading"],
        "rows": row_results,
        "checks": checks,
        "generated_at": utc_now(),
    }


def export_report_xlsx(conn, report_id: str, period: str) -> bytes:
    result = get_report(conn, report_id, period)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = result["title"][:31]
    sheet["A1"] = f"{result['title']}（{result['form_code']}）"
    sheet["A1"].font = Font(size=16, bold=True)
    sheet.merge_cells("A1:E1")
    sheet["A2"] = f"会计期间：{period}    单位：元"
    sheet.merge_cells("A2:E2")
    headers = ["行次", "项目", "辅助信息", result["primary_heading"], result["secondary_heading"]]
    for col, value in enumerate(headers, start=1):
        cell = sheet.cell(row=4, column=col, value=value)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E79")
        cell.alignment = Alignment(horizontal="center")
    for row_index, row in enumerate(result["rows"], start=5):
        sheet.cell(row=row_index, column=1, value=row["line_no"])
        sheet.cell(row=row_index, column=2, value=row["label"])
        sheet.cell(row=row_index, column=3, value=row.get("side") or "")
        for col, key in ((4, "primary_cents"), (5, "secondary_cents")):
            cell = sheet.cell(row=row_index, column=col, value=Decimal(row[key]) / Decimal(100))
            cell.number_format = '#,##0.00;[Red]-#,##0.00'
    sheet.column_dimensions["A"].width = 8
    sheet.column_dimensions["B"].width = 42
    sheet.column_dimensions["C"].width = 22
    sheet.column_dimensions["D"].width = 18
    sheet.column_dimensions["E"].width = 18
    for row_cells in sheet.iter_rows(min_row=4, max_row=4 + len(result["rows"])):
        for cell in row_cells:
            cell.alignment = Alignment(vertical="center", wrap_text=True)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()
