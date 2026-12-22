from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.config import repo_root
from app.db.connection import transaction
from app.domain.accounting_engine.formulas import (
    FormulaSyntaxError,
    parse_formula,
    referenced_calls,
)

ACCOUNT_CATEGORIES = frozenset({"ASSET", "LIABILITY", "EQUITY", "COST", "PROFIT_LOSS"})
AUX_TYPES = frozenset({"customer", "supplier", "department", "project"})
ACCOUNT_CODE_RE = re.compile(r"^[0-9]{4,12}$")

# 财会〔2011〕17号附录“会计科目表”的66个一级科目（5403按现行列报名称）。
OFFICIAL_ROOT_ACCOUNTS: dict[str, str] = {
    "1001": "库存现金",
    "1002": "银行存款",
    "1012": "其他货币资金",
    "1101": "短期投资",
    "1121": "应收票据",
    "1122": "应收账款",
    "1123": "预付账款",
    "1131": "应收股利",
    "1132": "应收利息",
    "1221": "其他应收款",
    "1401": "材料采购",
    "1402": "在途物资",
    "1403": "原材料",
    "1404": "材料成本差异",
    "1405": "库存商品",
    "1407": "商品进销差价",
    "1408": "委托加工物资",
    "1411": "周转材料",
    "1421": "消耗性生物资产",
    "1501": "长期债权投资",
    "1511": "长期股权投资",
    "1601": "固定资产",
    "1602": "累计折旧",
    "1604": "在建工程",
    "1605": "工程物资",
    "1606": "固定资产清理",
    "1621": "生产性生物资产",
    "1622": "生产性生物资产累计折旧",
    "1701": "无形资产",
    "1702": "累计摊销",
    "1801": "长期待摊费用",
    "1901": "待处理财产损溢",
    "2001": "短期借款",
    "2201": "应付票据",
    "2202": "应付账款",
    "2203": "预收账款",
    "2211": "应付职工薪酬",
    "2221": "应交税费",
    "2231": "应付利息",
    "2232": "应付利润",
    "2241": "其他应付款",
    "2401": "递延收益",
    "2501": "长期借款",
    "2701": "长期应付款",
    "3001": "实收资本",
    "3002": "资本公积",
    "3101": "盈余公积",
    "3103": "本年利润",
    "3104": "利润分配",
    "4001": "生产成本",
    "4101": "制造费用",
    "4301": "研发支出",
    "4401": "工程施工",
    "4403": "机械作业",
    "5001": "主营业务收入",
    "5051": "其他业务收入",
    "5111": "投资收益",
    "5301": "营业外收入",
    "5401": "主营业务成本",
    "5402": "其他业务成本",
    "5403": "税金及附加",
    "5601": "销售费用",
    "5602": "管理费用",
    "5603": "财务费用",
    "5711": "营业外支出",
    "5801": "所得税费用",
}

CASH_FLOW_GROUPS: dict[str, tuple[tuple[int, ...], tuple[int, ...]]] = {
    # category -> (inflow line numbers, outflow line numbers)
    "OPERATING": ((1, 2), (3, 4, 5, 6)),
    "INVESTING": ((8, 9, 10), (11, 12)),
    "FINANCING": ((14, 15), (16, 17, 18)),
}

REPORT_COLUMNS: dict[str, tuple[str, ...]] = {
    "balance_sheet": ("closing", "opening"),
    "income_statement": ("ytd", "mtd"),
    "cash_flow_statement": ("ytd", "mtd"),
}
REPORT_ROW_COUNTS: dict[str, int] = {
    "balance_sheet": 53,
    "income_statement": 32,
    "cash_flow_statement": 22,
}
REPORT_FUNCTIONS: dict[str, frozenset[str]] = {
    "balance_sheet": frozenset({"acct", "debit_side", "credit_side", "pnl_profit", "line"}),
    "income_statement": frozenset({"acct", "line"}),
    "cash_flow_statement": frozenset({"cf", "line", "cash_opening", "cash_closing"}),
}


class SeedValidationError(ValueError):
    def __init__(self, errors: Sequence[str]) -> None:
        self.errors = tuple(errors)
        super().__init__("Invalid seed data:\n- " + "\n- ".join(self.errors))


@dataclass(frozen=True, slots=True)
class SeedBundle:
    accounts: tuple[Mapping[str, Any], ...]
    cash_flow_items: tuple[Mapping[str, Any], ...]
    report_formulas: Mapping[str, Any]


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def validate_accounts(accounts: Sequence[Mapping[str, Any]]) -> list[str]:
    errors: list[str] = []
    by_code: dict[str, Mapping[str, Any]] = {}
    child_counts: dict[str, int] = {}

    for index, account in enumerate(accounts):
        label = f"accounts[{index}]"
        if not isinstance(account, Mapping):
            errors.append(f"{label}: must be an object")
            continue
        required = {
            "code",
            "name",
            "parent_code",
            "category",
            "direction",
            "is_leaf",
            "aux_types",
            "is_active",
        }
        missing = sorted(required - set(account))
        if missing:
            errors.append(f"{label}: missing fields {missing}")
            continue
        code = account["code"]
        name = account["name"]
        parent = account["parent_code"]
        if not isinstance(code, str) or not ACCOUNT_CODE_RE.fullmatch(code):
            errors.append(f"{code!r}: code must contain 4-12 digits")
            continue
        if code in by_code:
            errors.append(f"{code}: duplicate account code")
            continue
        if not isinstance(name, str) or not name.strip():
            errors.append(f"{code}: name must be non-empty")
        if parent is not None and (not isinstance(parent, str) or not parent):
            errors.append(f"{code}: parent_code must be null or a non-empty string")
        if account["category"] not in ACCOUNT_CATEGORIES:
            errors.append(f"{code}: invalid category {account['category']!r}")
        if account["direction"] not in (1, -1) or not _is_int(account["direction"]):
            errors.append(f"{code}: direction must be integer 1 or -1")
        if not isinstance(account["is_leaf"], bool):
            errors.append(f"{code}: is_leaf must be boolean")
        if not isinstance(account["is_active"], bool):
            errors.append(f"{code}: is_active must be boolean")
        aux_types = account["aux_types"]
        if (
            not isinstance(aux_types, list)
            or any(not isinstance(item, str) or item not in AUX_TYPES for item in aux_types)
            or len(aux_types) != len(set(aux_types))
        ):
            errors.append(f"{code}: aux_types must be a unique list drawn from {sorted(AUX_TYPES)}")
        by_code[code] = account
        if isinstance(parent, str):
            child_counts[parent] = child_counts.get(parent, 0) + 1

    for code, account in by_code.items():
        parent = account["parent_code"]
        if parent is not None:
            if parent not in by_code:
                errors.append(f"{code}: orphan account, parent {parent!r} does not exist")
            elif parent == code:
                errors.append(f"{code}: account cannot be its own parent")
            else:
                if not code.startswith(parent):
                    errors.append(f"{code}: child code must start with parent code {parent!r}")
                if account["category"] != by_code[parent]["category"]:
                    errors.append(f"{code}: category must match parent {parent!r}")
        elif account["is_leaf"] is not True:
            pass

        # Follow the parent chain to detect cycles and missing ancestors.
        seen: set[str] = {code}
        cursor = parent
        while isinstance(cursor, str) and cursor in by_code:
            if cursor in seen:
                errors.append(f"{code}: parent chain contains a cycle")
                break
            seen.add(cursor)
            cursor = by_code[cursor]["parent_code"]

        actual_leaf = child_counts.get(code, 0) == 0
        if account["is_leaf"] is not actual_leaf:
            errors.append(
                f"{code}: is_leaf={account['is_leaf']!r} disagrees with child count "
                f"{child_counts.get(code, 0)}"
            )
        if not actual_leaf and account["aux_types"]:
            errors.append(f"{code}: only leaf accounts may declare aux_types")

    roots = {code: account for code, account in by_code.items() if account["parent_code"] is None}
    if len(roots) != len(OFFICIAL_ROOT_ACCOUNTS):
        errors.append(
            f"expected {len(OFFICIAL_ROOT_ACCOUNTS)} first-level accounts, found {len(roots)}"
        )
    for code, expected_name in OFFICIAL_ROOT_ACCOUNTS.items():
        root = roots.get(code)
        if root is None:
            errors.append(f"missing official first-level account {code} {expected_name}")
        elif root["name"] != expected_name:
            errors.append(
                f"first-level account {code}: expected name {expected_name!r}, got {root['name']!r}"
            )
    for code in sorted(set(roots) - set(OFFICIAL_ROOT_ACCOUNTS)):
        errors.append(f"unexpected first-level account {code} {roots[code]['name']!r}")
    return errors


def validate_cash_flow_items(items: Sequence[Mapping[str, Any]]) -> list[str]:
    errors: list[str] = []
    expected: dict[str, tuple[str, int]] = {}
    for category, (inflows, outflows) in CASH_FLOW_GROUPS.items():
        for number in inflows:
            expected[f"{number:02d}"] = (category, 1)
        for number in outflows:
            expected[f"{number:02d}"] = (category, -1)

    seen: set[str] = set()
    for index, item in enumerate(items):
        label = f"cash_flow_items[{index}]"
        if not isinstance(item, Mapping):
            errors.append(f"{label}: must be an object")
            continue
        missing = {
            "code",
            "name",
            "category",
            "direction",
            "sort_order",
        } - set(item)
        if missing:
            errors.append(f"{label}: missing fields {sorted(missing)}")
            continue
        code = item["code"]
        if code in seen:
            errors.append(f"{code}: duplicate cash-flow item code")
            continue
        seen.add(code)
        if code not in expected:
            errors.append(f"{code}: unexpected cash-flow classification code")
            continue
        if item["category"] != expected[code][0] or item["direction"] != expected[code][1]:
            errors.append(
                f"{code}: expected category={expected[code][0]} direction={expected[code][1]}"
            )
        if not isinstance(item["name"], str) or not item["name"].strip():
            errors.append(f"{code}: name must be non-empty")
        if not _is_int(item["sort_order"]) or item["sort_order"] < 0:
            errors.append(f"{code}: sort_order must be a non-negative integer")
    for code in sorted(set(expected) - seen):
        errors.append(f"missing cash-flow item {code}")
    return errors


def _validate_formula(
    formula: Any,
    *,
    report_id: str,
    location: str,
    accounts: set[str],
    flow_codes: set[str],
    selectable_lines: set[str],
) -> list[str]:
    errors: list[str] = []
    try:
        tree = parse_formula(formula)
    except FormulaSyntaxError as exc:
        return [f"{location}: {exc}"]
    allowed_functions = REPORT_FUNCTIONS[report_id]
    for call in referenced_calls(tree):
        if call.name not in allowed_functions:
            errors.append(
                f"{location}: function {call.name!r} is not allowed in {report_id}"
            )
            continue
        if call.name == "line":
            if len(call.args) != 1 or not hasattr(call.args[0], "value"):
                errors.append(f"{location}: line() requires one quoted line number")
                continue
            line_no = str(call.args[0].value)
            if line_no not in selectable_lines:
                errors.append(f"{location}: line({line_no!r}) is not a known/prior row")
        elif call.name in {"acct", "debit_side", "credit_side"}:
            if len(call.args) != 1 or getattr(call.args[0], "value", None) not in accounts:
                errors.append(f"{location}: {call.name}() references an unknown account")
        elif call.name == "pnl_profit":
            if call.args:
                errors.append(f"{location}: pnl_profit() takes no arguments")
        elif call.name == "cf":
            if len(call.args) != 1 or str(getattr(call.args[0], "value", "")) not in flow_codes:
                errors.append(f"{location}: cf() references an unknown cash-flow code")
        elif call.name in {"cash_opening", "cash_closing"}:
            if call.args:
                errors.append(f"{location}: {call.name}() takes no arguments")
    return errors


def validate_report_formulas(
    document: Mapping[str, Any], accounts: set[str], flow_codes: set[str]
) -> list[str]:
    errors: list[str] = []
    reports = document.get("reports")
    if not isinstance(reports, list):
        return ["report_formulas.reports must be an array"]
    by_id: dict[str, Mapping[str, Any]] = {}
    for report in reports:
        if not isinstance(report, Mapping):
            errors.append("report must be an object")
            continue
        report_id = report.get("id")
        if report_id in by_id:
            errors.append(f"duplicate report id {report_id!r}")
            continue
        if report_id not in REPORT_COLUMNS:
            errors.append(f"unexpected report id {report_id!r}")
            continue
        by_id[report_id] = report
        columns = report.get("columns")
        keys: list[str] = []
        if isinstance(columns, list):
            keys = [column.get("key") for column in columns if isinstance(column, Mapping)]
        if tuple(keys) != REPORT_COLUMNS[report_id]:
            errors.append(
                f"{report_id}: columns must be {list(REPORT_COLUMNS[report_id])}, got {keys}"
            )
        rows = report.get("rows")
        if not isinstance(rows, list):
            errors.append(f"{report_id}: rows must be an array")
            continue
        if len(rows) != REPORT_ROW_COUNTS[report_id]:
            errors.append(
                f"{report_id}: expected {REPORT_ROW_COUNTS[report_id]} rows, got {len(rows)}"
            )
        sections = {
            section.get("key")
            for section in report.get("sections", [])
            if isinstance(section, Mapping)
        }
        seen_lines: set[str] = set()
        for index, row in enumerate(rows):
            if not isinstance(row, Mapping):
                errors.append(f"{report_id}.rows[{index}]: must be an object")
                continue
            line_no = row.get("line_no")
            label = row.get("label")
            if not isinstance(line_no, str) or not line_no:
                errors.append(f"{report_id}.rows[{index}]: line_no must be a non-empty string")
                continue
            if line_no in seen_lines:
                errors.append(f"{report_id}: duplicate line_no {line_no!r}")
            if not isinstance(label, str) or not label.strip():
                errors.append(f"{report_id} line {line_no}: label must be non-empty")
            if sections and row.get("section") not in sections:
                errors.append(f"{report_id} line {line_no}: unknown section {row.get('section')!r}")
            if row.get("kind") not in {"item", "memo", "subtotal", "total"}:
                errors.append(f"{report_id} line {line_no}: invalid kind {row.get('kind')!r}")
            errors.extend(
                _validate_formula(
                    row.get("formula"),
                    report_id=report_id,
                    location=f"{report_id} line {line_no}",
                    accounts=accounts,
                    flow_codes=flow_codes,
                    selectable_lines=seen_lines,
                )
            )
            seen_lines.add(line_no)

        checks = report.get("checks")
        if not isinstance(checks, list) or not checks:
            errors.append(f"{report_id}: at least one reconciliation check is required")
            continue
        seen_checks: set[str] = set()
        for index, check in enumerate(checks):
            if not isinstance(check, Mapping):
                errors.append(f"{report_id}.checks[{index}]: must be an object")
                continue
            code = check.get("code")
            if not isinstance(code, str) or not code:
                errors.append(f"{report_id}.checks[{index}]: code must be non-empty")
            elif code in seen_checks:
                errors.append(f"{report_id}: duplicate check code {code!r}")
            seen_checks.add(str(code))
            if not isinstance(check.get("label"), str) or not check["label"].strip():
                errors.append(f"{report_id} check {code}: label must be non-empty")
            if not isinstance(check.get("default_visible"), bool):
                errors.append(
                    f"{report_id} check {code}: default_visible must be a boolean"
                )
            errors.extend(
                _validate_formula(
                    check.get("formula"),
                    report_id=report_id,
                    location=f"{report_id} check {code}",
                    accounts=accounts,
                    flow_codes=flow_codes,
                    selectable_lines=seen_lines,
                )
            )

    for report_id in REPORT_COLUMNS:
        if report_id not in by_id:
            errors.append(f"missing report {report_id}")
    return errors


def load_seed_bundle(seeds_dir: str | Path | None = None) -> SeedBundle:
    directory = Path(seeds_dir) if seeds_dir is not None else repo_root() / "seeds"
    accounts_doc = _load_json(directory / "small_biz_accounts.json")
    cash_doc = _load_json(directory / "cash_flow_items.json")
    formula_doc = _load_json(directory / "report_formulas.json")

    accounts = accounts_doc.get("accounts") if isinstance(accounts_doc, Mapping) else None
    items = cash_doc.get("items") if isinstance(cash_doc, Mapping) else None
    if not isinstance(accounts, list) or not isinstance(items, list):
        raise SeedValidationError(["seed JSON root must contain the expected arrays"])

    errors: list[str] = []
    errors.extend(validate_accounts(accounts))
    errors.extend(validate_cash_flow_items(items))
    account_codes = {
        account.get("code")
        for account in accounts
        if isinstance(account, Mapping) and isinstance(account.get("code"), str)
    }
    flow_codes = {
        item.get("code")
        for item in items
        if isinstance(item, Mapping) and isinstance(item.get("code"), str)
    }
    if isinstance(formula_doc, Mapping):
        errors.extend(validate_report_formulas(formula_doc, account_codes, flow_codes))
    else:
        errors.append("report_formulas.json root must be an object")
    if errors:
        raise SeedValidationError(errors)
    return SeedBundle(
        accounts=tuple(accounts),
        cash_flow_items=tuple(items),
        report_formulas=formula_doc,
    )


def _account_depth(account: Mapping[str, Any], by_code: Mapping[str, Mapping[str, Any]]) -> int:
    depth = 0
    parent = account["parent_code"]
    while isinstance(parent, str):
        depth += 1
        parent = by_code[parent]["parent_code"]
    return depth


def seed_ledger(conn: sqlite3.Connection, seeds_dir: str | Path | None = None) -> SeedBundle:
    """Insert preset accounts and cash-flow items idempotently.

    Existing rows are preserved (ON CONFLICT DO NOTHING), so later user edits to a
    preset account are not overwritten by a repeated initialization.
    """
    bundle = load_seed_bundle(seeds_dir)
    account_map = {account["code"]: account for account in bundle.accounts}
    ordered_accounts = sorted(
        bundle.accounts,
        key=lambda account: (_account_depth(account, account_map), account["code"]),
    )
    with transaction(conn):
        for account in ordered_accounts:
            conn.execute(
                """
                INSERT INTO accounts
                    (code, name, parent_code, category, direction, is_leaf, aux_types, is_active)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(code) DO NOTHING
                """,
                (
                    account["code"],
                    account["name"],
                    account["parent_code"],
                    account["category"],
                    account["direction"],
                    int(account["is_leaf"]),
                    json.dumps(account["aux_types"], ensure_ascii=False, separators=(",", ":")),
                    int(account["is_active"]),
                ),
            )
        for item in bundle.cash_flow_items:
            conn.execute(
                """
                INSERT INTO cash_flow_items (code, name, category, direction, sort_order)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(code) DO NOTHING
                """,
                (
                    item["code"],
                    item["name"],
                    item["category"],
                    item["direction"],
                    item["sort_order"],
                ),
            )
    return bundle
