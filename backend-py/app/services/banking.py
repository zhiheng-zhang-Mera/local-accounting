from __future__ import annotations

import csv
import hashlib
import io
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from openpyxl import load_workbook

from app.db.connection import transaction
from app.domain.accounting_engine.engine import (
    AccountingError,
    cash_leaf_codes,
    parse_account,
    validate_date_and_period,
)
from app.services import accounting as svc
from app.services import ledger_manager


REQUIRED_HEADERS = ("tx_date", "counterparty", "summary", "amount")


def _extract_rows_csv(data: bytes) -> list[dict[str, Any]]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise AccountingError("BANK_IMPORT_INVALID", "CSV 文件必须使用 UTF-8 编码") from exc
    reader = csv.DictReader(io.StringIO(text))
    headers = [(name or "").strip() for name in (reader.fieldnames or [])]
    missing = [name for name in REQUIRED_HEADERS if name not in headers]
    if missing:
        raise AccountingError("BANK_IMPORT_INVALID", f"CSV 表头缺少列：{', '.join(missing)}（需要 tx_date,counterparty,summary,amount）")
    result: list[dict[str, Any]] = []
    for index, row in enumerate(reader, start=2):
        if not any(str(value or "").strip() for value in row.values()):
            continue
        result.append({"row": index, **{key: row.get(key, "") for key in REQUIRED_HEADERS}})
    return result


def _extract_rows_xlsx(data: bytes) -> list[dict[str, Any]]:
    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        sheet = workbook.active
        values = list(sheet.iter_rows(values_only=True))
        workbook.close()
    except Exception as exc:
        raise AccountingError("BANK_IMPORT_INVALID", "无法读取 Excel 文件，请确认是有效的 .xlsx 工作簿") from exc
    if not values:
        raise AccountingError("BANK_IMPORT_INVALID", "银行流水文件为空")
    headers = [str(value or "").strip() for value in values[0]]
    missing = [name for name in REQUIRED_HEADERS if name not in headers]
    if missing:
        raise AccountingError("BANK_IMPORT_INVALID", f"Excel 首行缺少列：{', '.join(missing)}（需要 tx_date,counterparty,summary,amount）")
    header_index = {name: headers.index(name) for name in REQUIRED_HEADERS}
    result: list[dict[str, Any]] = []
    for row_number, row in enumerate(values[1:], start=2):
        if not any(value is not None and str(value).strip() for value in row):
            continue
        record = {"row": row_number}
        for name, col in header_index.items():
            record[name] = row[col] if col < len(row) else ""
        result.append(record)
    return result


def _amount_to_cents(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        raise ValueError("金额不能为空或布尔值")
    text = str(value).strip().replace(",", "")
    if not text:
        raise ValueError("金额不能为空")
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError("金额不是有效数字") from exc
    if not amount.is_finite():
        raise ValueError("金额不是有限数字")
    cents_decimal = amount * Decimal(100)
    if cents_decimal != cents_decimal.to_integral_value():
        raise ValueError("金额最多保留两位小数")
    cents = int(cents_decimal)
    if cents == 0:
        raise ValueError("金额不能为 0")
    return cents


def import_bank_statements(conn, file_name: str, data: bytes, account_code: str) -> dict[str, Any]:
    accounts = {info.code: info for info in svc.account_infos(conn)}
    account = accounts.get(account_code)
    if account is None:
        raise AccountingError("ACCOUNT_NOT_FOUND", f"科目 {account_code} 不存在")
    if not account.is_leaf or not account.is_active:
        raise AccountingError("ACCOUNT_NOT_LEAF", "银行流水必须导入到启用的末级现金/银行科目")
    if account_code not in cash_leaf_codes(accounts.values()):
        raise AccountingError("BANK_ACCOUNT_INVALID", "银行流水只能导入到库存现金、银行存款或其他货币资金末级科目")
    if not file_name.lower().endswith((".csv", ".xlsx")):
        raise AccountingError("BANK_IMPORT_INVALID", "仅支持 .csv 或 .xlsx 银行流水文件")
    rows = _extract_rows_csv(data) if file_name.lower().endswith(".csv") else _extract_rows_xlsx(data)
    if not rows:
        raise AccountingError("BANK_IMPORT_INVALID", "文件中没有可导入的流水记录")
    if len(rows) > 5000:
        raise AccountingError("BANK_IMPORT_INVALID", "单次导入最多 5000 条银行流水")
    parsed: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for row in rows:
        try:
            date_value, period = validate_date_and_period(str(row["tx_date"]).strip()[:10])
            if not str(row["tx_date"]).strip():
                raise ValueError("交易日期不能为空")
            cents = _amount_to_cents(row["amount"])
            parsed.append(
                {
                    "period": period,
                    "tx_date": date_value,
                    "counterparty": str(row.get("counterparty") or "").strip(),
                    "summary": str(row.get("summary") or "").strip(),
                    "amount_cents": cents,
                }
            )
        except (ValueError, AccountingError) as exc:
            message = exc.message if isinstance(exc, AccountingError) else str(exc)
            errors.append({"row": row["row"], "message": message})
    if errors:
        raise AccountingError("BANK_IMPORT_INVALID", "银行流水存在无效行，未导入任何数据", {"errors": errors[:50]})
    file_hash = hashlib.sha256(data).hexdigest()
    now = ledger_manager.utc_now()
    with transaction(conn):
        cursor = conn.execute(
            "INSERT INTO bank_import_batches(file_name, file_sha256, account_code, total_rows, created_at) VALUES (?, ?, ?, ?, ?)",
            (file_name, file_hash, account_code, len(parsed), now),
        )
        batch_id = int(cursor.lastrowid)
        for item in parsed:
            conn.execute(
                "INSERT INTO bank_statements(account_code, tx_date, counterparty, summary, amount_cents, import_batch_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (account_code, item["tx_date"], item["counterparty"], item["summary"], item["amount_cents"], batch_id, now),
            )
        svc.insert_audit(conn, "BANK_IMPORT", "bank_import_batch", batch_id, None, "system", {"file_name": file_name, "rows": len(parsed)})
    return {
        "batch_id": batch_id,
        "file_name": file_name,
        "account_code": account_code,
        "total_rows": len(parsed),
        "file_sha256": file_hash,
    }


def _statement_response(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "account_code": row["account_code"],
        "tx_date": row["tx_date"],
        "counterparty": row["counterparty"],
        "summary": row["summary"],
        "amount_cents": row["amount_cents"],
        "linked_voucher_id": row["linked_voucher_id"],
        "import_batch_id": row["import_batch_id"],
        "created_at": row["created_at"],
    }


def list_bank_statements(
    conn,
    *,
    account_code: str | None = None,
    import_batch_id: int | None = None,
    linked: str = "all",
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    where = "1=1"
    params: list[Any] = []
    if account_code:
        where += " AND account_code = ?"
        params.append(account_code)
    if import_batch_id is not None:
        where += " AND import_batch_id = ?"
        params.append(import_batch_id)
    if linked == "linked":
        where += " AND linked_voucher_id IS NOT NULL"
    elif linked == "unlinked":
        where += " AND linked_voucher_id IS NULL"
    total = int(svc.one(conn, f"SELECT COUNT(*) AS c FROM bank_statements WHERE {where}", tuple(params))["c"])
    offset = (page - 1) * page_size
    data = svc.rows(conn, f"SELECT * FROM bank_statements WHERE {where} ORDER BY tx_date DESC, id DESC LIMIT ? OFFSET ?", tuple(params + [page_size, offset]))
    return {"items": [_statement_response(row) for row in data], "total": total, "page": page, "page_size": page_size}


def generate_vouchers(conn, payload: dict[str, Any]) -> dict[str, Any]:
    actor = payload["actor"]
    items = payload["items"]
    if not items:
        raise AccountingError("BANK_MAPPING_REQUIRED", "至少选择一条银行流水并指定对方科目")
    accounts = {info.code: info for info in svc.account_infos(conn)}
    cash_leaves = cash_leaf_codes(accounts.values())
    seen_statements: set[int] = set()
    created_ids: list[int] = []
    with transaction(conn):
        for mapping in items:
            statement_id = int(mapping["statement_id"])
            if statement_id in seen_statements:
                raise AccountingError("BANK_STATEMENT_DUPLICATE", f"银行流水 {statement_id} 在本次映射中重复出现")
            seen_statements.add(statement_id)
            statement = svc.one(conn, "SELECT * FROM bank_statements WHERE id = ?", (statement_id,))
            if statement is None:
                raise AccountingError("BANK_STATEMENT_NOT_FOUND", f"银行流水 {statement_id} 不存在", status_code=404)
            if statement["linked_voucher_id"] is not None:
                raise AccountingError("BANK_STATEMENT_ALREADY_LINKED", f"银行流水 {statement_id} 已生成过凭证", status_code=409)
            bank_account = accounts.get(statement["account_code"])
            counter_account = accounts.get(mapping["counter_account_code"])
            if bank_account is None or not bank_account.is_leaf or not bank_account.is_active:
                raise AccountingError("ACCOUNT_NOT_LEAF", f"银行流水所属科目 {statement['account_code']} 不可用")
            if counter_account is None:
                raise AccountingError("ACCOUNT_NOT_FOUND", f"对方科目 {mapping['counter_account_code']} 不存在")
            if not counter_account.is_leaf or not counter_account.is_active:
                raise AccountingError("ACCOUNT_NOT_LEAF", f"对方科目 {counter_account.code} 必须是启用的末级科目")
            counter_is_cash = counter_account.code in cash_leaves
            cash_flow_code = None if counter_is_cash else mapping.get("cash_flow_code")
            if not counter_is_cash and not cash_flow_code:
                raise AccountingError(
                    "CASH_FLOW_REQUIRED",
                    f"银行流水 {statement_id} 转入/转出非现金科目时必须指定现金流量项目",
                    {"statement_id": statement_id, "line_nos": [1]},
                )
            amount = int(statement["amount_cents"])
            abs_amount = abs(amount)
            summary = mapping.get("summary") or statement["summary"] or statement["counterparty"] or "银行流水生成凭证"
            counter_aux = mapping.get("counter_aux_item_id")
            if amount > 0:
                lines = [
                    {"summary": summary, "account_code": bank_account.code, "aux_item_id": None, "debit_cents": abs_amount, "credit_cents": 0, "cash_flow_code": cash_flow_code},
                    {"summary": summary, "account_code": counter_account.code, "aux_item_id": counter_aux, "debit_cents": 0, "credit_cents": abs_amount, "cash_flow_code": None},
                ]
            else:
                lines = [
                    {"summary": summary, "account_code": counter_account.code, "aux_item_id": counter_aux, "debit_cents": abs_amount, "credit_cents": 0, "cash_flow_code": None},
                    {"summary": summary, "account_code": bank_account.code, "aux_item_id": None, "debit_cents": 0, "credit_cents": abs_amount, "cash_flow_code": cash_flow_code},
                ]
            voucher_payload = {
                "voucher_date": statement["tx_date"],
                "voucher_word": "记",
                "prepared_by": actor,
                "lines": lines,
            }
            voucher_id = svc._insert_voucher_tx(conn, voucher_payload, source="BANK_IMPORT", actor=actor)
            conn.execute("UPDATE bank_statements SET linked_voucher_id = ? WHERE id = ?", (voucher_id, statement_id))
            svc.insert_audit(conn, "BANK_STATEMENT_GENERATE", "bank_statement", statement_id, statement["tx_date"][:7], actor, {"voucher_id": voucher_id})
            created_ids.append(voucher_id)
        vouchers = [svc.get_voucher(conn, voucher_id) for voucher_id in created_ids]
    return {"vouchers": vouchers}
