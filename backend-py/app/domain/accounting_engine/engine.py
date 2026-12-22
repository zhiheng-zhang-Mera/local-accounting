from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date
from typing import Any, Iterable, Mapping


class AccountingError(Exception):
    def __init__(self, code: str, message: str, details: Any = None, status_code: int = 422):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class AccountInfo:
    code: str
    name: str
    parent_code: str | None
    category: str
    direction: int
    is_leaf: bool
    aux_types: tuple[str, ...]
    is_active: bool


def parse_account(row: Mapping[str, Any]) -> AccountInfo:
    import json

    return AccountInfo(
        code=row["code"],
        name=row["name"],
        parent_code=row["parent_code"],
        category=row["category"],
        direction=int(row["direction"]),
        is_leaf=bool(row["is_leaf"]),
        aux_types=tuple(json.loads(row["aux_types"] or "[]")),
        is_active=bool(row["is_active"]),
    )


def account_tree(accounts: Iterable[AccountInfo]) -> tuple[dict[str, AccountInfo], dict[str, list[str]]]:
    """Return lookup by code and leaf-descendant codes (including self when leaf)."""
    by_code = {account.code: account for account in accounts}
    children: dict[str, list[str]] = {}
    for account in accounts:
        if account.parent_code:
            children.setdefault(account.parent_code, []).append(account.code)

    def descendants(code: str) -> list[str]:
        account = by_code.get(code)
        if account is None:
            return []
        if account.is_leaf:
            return [code]
        result: list[str] = []
        for child in children.get(code, []):
            result.extend(descendants(child))
        return result

    leaf_map = {code: descendants(code) for code in by_code}
    return by_code, leaf_map


def cash_leaf_codes(accounts: Iterable[AccountInfo]) -> set[str]:
    _, leaf_map = account_tree(accounts)
    result: set[str] = set()
    for root in ("1001", "1002", "1012"):
        result.update(leaf_map.get(root, []))
    return result


def _check_aux(
    account: AccountInfo,
    aux_item_id: int | None,
    aux_items: Mapping[int, Mapping[str, Any]],
) -> None:
    if account.aux_types:
        if aux_item_id is None:
            raise AccountingError(
                "AUX_REQUIRED",
                f"科目 {account.code} {account.name} 必须指定辅助核算项（{'/'.join(account.aux_types)}）",
            )
        item = aux_items.get(aux_item_id)
        if item is None:
            raise AccountingError("AUX_NOT_FOUND", f"辅助核算项 {aux_item_id} 不存在")
        if not item["is_active"]:
            raise AccountingError("AUX_INACTIVE", f"辅助核算项 {item['name']} 已停用")
        if item["aux_type"] not in account.aux_types:
            raise AccountingError(
                "AUX_TYPE_MISMATCH",
                f"科目 {account.code} 需要 {'/'.join(account.aux_types)} 辅助核算，所选辅助项类型为 {item['aux_type']}",
            )
    elif aux_item_id is not None:
        raise AccountingError("AUX_NOT_ALLOWED", f"科目 {account.code} {account.name} 未启用辅助核算，不能指定辅助项")


def validate_voucher_lines(
    accounts: Iterable[AccountInfo],
    aux_items: Mapping[int, Mapping[str, Any]],
    lines: list[Mapping[str, Any]],
    cash_flow_codes: set[str],
) -> None:
    """Validate all hard invariants. Raises AccountingError on the first problem."""
    if len(lines) < 2:
        raise AccountingError("VOUCHER_TOO_FEW_LINES", "凭证至少需要两条分录")
    by_code, _ = account_tree(accounts)
    cash_leaves = cash_leaf_codes(accounts)
    total_debit = 0
    total_credit = 0
    cash_line_nos: list[int] = []
    for index, line in enumerate(lines, start=1):
        account = by_code.get(str(line.get("account_code", "")))
        debit = line.get("debit_cents", 0)
        credit = line.get("credit_cents", 0)
        if not isinstance(debit, int) or isinstance(debit, bool) or debit < 0:
            raise AccountingError("LINE_AMOUNT_INVALID", f"第 {index} 行借方金额必须为非负整数分")
        if not isinstance(credit, int) or isinstance(credit, bool) or credit < 0:
            raise AccountingError("LINE_AMOUNT_INVALID", f"第 {index} 行贷方金额必须为非负整数分")
        if (debit > 0) == (credit > 0):
            raise AccountingError(
                "LINE_AMOUNT_INVALID",
                f"第 {index} 行必须且只能一方金额大于 0",
                {"line_no": index},
            )
        if not str(line.get("summary", "")).strip():
            raise AccountingError("LINE_SUMMARY_REQUIRED", f"第 {index} 行摘要不能为空")
        if account is None:
            raise AccountingError("ACCOUNT_NOT_FOUND", f"第 {index} 行科目 {line.get('account_code')} 不存在")
        if not account.is_active:
            raise AccountingError("ACCOUNT_INACTIVE", f"第 {index} 行科目 {account.code} {account.name} 已停用")
        if not account.is_leaf:
            raise AccountingError("ACCOUNT_NOT_LEAF", f"第 {index} 行科目 {account.code} {account.name} 不是末级科目")
        _check_aux(account, line.get("aux_item_id"), aux_items)
        cash_flow_code = line.get("cash_flow_code")
        if cash_flow_code is not None and cash_flow_code not in cash_flow_codes:
            raise AccountingError("CASH_FLOW_NOT_FOUND", f"第 {index} 行现金流量项目 {cash_flow_code} 不存在")
        if account.code in cash_leaves:
            cash_line_nos.append(index)
        elif cash_flow_code is not None:
            raise AccountingError(
                "CASH_FLOW_NOT_ALLOWED",
                f"第 {index} 行不是库存现金/银行存款/其他货币资金科目，不能指定现金流量项目",
            )
        total_debit += debit
        total_credit += credit
    if total_debit != total_credit:
        raise AccountingError(
            "VOUCHER_UNBALANCED",
            f"借贷不平衡：借方合计 {total_debit} 分，贷方合计 {total_credit} 分",
            {"debit_total_cents": total_debit, "credit_total_cents": total_credit},
        )
    if cash_line_nos:
        pure_internal = len(cash_line_nos) == len(lines)
        if pure_internal:
            tagged = [i for i in cash_line_nos if lines[i - 1].get("cash_flow_code") is not None]
            if tagged:
                raise AccountingError(
                    "CASH_FLOW_NOT_ALLOWED_INTERNAL",
                    "纯内部资金划转不应指定现金流量项目",
                    {"line_nos": tagged},
                )
        else:
            missing = [i for i in cash_line_nos if lines[i - 1].get("cash_flow_code") is None]
            if missing:
                raise AccountingError(
                    "CASH_FLOW_REQUIRED",
                    "涉及现金类科目的非内部划转必须为现金类分录指定现金流量项目",
                    {"line_nos": missing},
                )


def validate_date_and_period(value: str) -> tuple[str, str]:
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise AccountingError("INVALID_DATE", f"无效日期：{value}") from exc
    if len(value) != 10:
        raise AccountingError("INVALID_DATE", "日期格式必须为 YYYY-MM-DD")
    return value, value[:7]


def validate_period(value: str) -> str:
    if not isinstance(value, str) or len(value) != 7 or value[4] != "-":
        raise AccountingError("INVALID_PERIOD", "期间格式必须为 YYYY-MM")
    try:
        year = int(value[:4])
        month = int(value[5:7])
    except ValueError as exc:
        raise AccountingError("INVALID_PERIOD", "期间格式必须为 YYYY-MM") from exc
    if not 2000 <= year <= 9999 or not 1 <= month <= 12:
        raise AccountingError("INVALID_PERIOD", "期间超出有效范围")
    return value


def period_end(value: str) -> str:
    year, month = int(value[:4]), int(value[5:7])
    return f"{year:04d}-{month:02d}-{calendar.monthrange(year, month)[1]:02d}"


def period_range(from_period: str, to_period: str) -> list[str]:
    validate_period(from_period)
    validate_period(to_period)
    start = int(from_period[:4]) * 12 + int(from_period[5:7]) - 1
    end = int(to_period[:4]) * 12 + int(to_period[5:7]) - 1
    if end < start:
        raise AccountingError("INVALID_PERIOD_RANGE", "结束期间不能早于开始期间")
    if end - start > 12:
        raise AccountingError("PERIOD_RANGE_TOO_LARGE", "总账查询期间范围最多 12 个月")
    result = []
    for serial in range(start, end + 1):
        result.append(f"{serial // 12:04d}-{serial % 12 + 1:02d}")
    return result


def opening_raw(opening_cents: int, direction: int) -> int:
    """Convert direction-signed opening cents into debit-positive raw cents."""
    return opening_cents * direction


def split_raw(raw_cents: int) -> tuple[int, int]:
    return (raw_cents, 0) if raw_cents >= 0 else (0, -raw_cents)


def balance_side(raw_cents: int) -> str:
    return "DEBIT" if raw_cents >= 0 else "CREDIT"


def natural_from_raw(raw_cents: int, direction: int) -> int:
    return raw_cents * direction


def debt_status(receivable_cents: int, payable_cents: int) -> tuple[bool, str]:
    customer_owes = receivable_cents > 0
    we_owe = payable_cents > 0
    if customer_owes and we_owe:
        return True, "BOTH"
    if customer_owes:
        return True, "CUSTOMER_OWES"
    if we_owe:
        return True, "WE_OWE"
    return False, "SETTLED"
