from __future__ import annotations

import io
import json
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill

from app.db.connection import transaction
from app.domain.accounting_engine.engine import AccountingError, validate_period
from app.services import accounting as svc

ACCOUNT_HEADERS = ["科目编码", "科目名称", "上级科目编码", "类别", "方向", "辅助核算", "启用状态"]
VOUCHER_HEADERS = ["凭证日期", "凭证字", "凭证号", "制单人", "行号", "摘要", "科目编码", "辅助核算ID", "借方金额(元)", "贷方金额(元)", "现金流量项目编码"]
CATEGORY_MAP = {
    "资产": "ASSET", "ASSET": "ASSET", "负债": "LIABILITY", "LIABILITY": "LIABILITY",
    "所有者权益": "EQUITY", "权益": "EQUITY", "EQUITY": "EQUITY", "成本": "COST", "COST": "COST",
    "损益": "PROFIT_LOSS", "PROFIT_LOSS": "PROFIT_LOSS",
}
CATEGORY_LABEL = {"ASSET": "资产", "LIABILITY": "负债", "EQUITY": "所有者权益", "COST": "成本", "PROFIT_LOSS": "损益"}
AUX_MAP = {
    "客户": "customer", "customer": "customer", "供应商": "supplier", "supplier": "supplier",
    "部门": "department", "department": "department", "项目": "project", "project": "project",
}
AUX_LABEL = {"customer": "客户", "supplier": "供应商", "department": "部门", "project": "项目"}


def _header_map(headers: list[Any], expected: list[str], label: str) -> dict[str, int]:
    names = [str(item or "").strip() for item in headers]
    mapping = {name: names.index(name) for name in expected if name in names}
    missing = [name for name in expected if name not in mapping]
    if missing:
        raise AccountingError("IMPORT_FAILED", f"{label} 缺少列：{', '.join(missing)}", {"missing": missing})
    return mapping


def _style_header(sheet, column_count: int) -> None:
    for col in range(1, column_count + 1):
        cell = sheet.cell(row=1, column=col)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1D5FA8")
        cell.alignment = Alignment(horizontal="center")
    sheet.freeze_panes = "A2"


def _parse_cents(value: Any) -> int:
    if value is None or str(value).strip() == "":
        return 0
    if isinstance(value, bool):
        raise ValueError("金额不能为布尔值")
    try:
        amount = Decimal(str(value).replace(",", "").strip())
    except InvalidOperation as exc:
        raise ValueError("金额不是有效数字") from exc
    cents = amount * Decimal(100)
    if cents != cents.to_integral_value():
        raise ValueError("金额最多保留两位小数")
    return int(cents)


def _parse_active(value: Any) -> bool:
    text = str(value or "").strip().lower()
    if text in ("", "1", "true", "yes", "启用", "是"):
        return True
    if text in ("0", "false", "no", "停用", "否"):
        return False
    raise ValueError("启用状态只能填启用/停用")


def _parse_aux(value: Any) -> list[str]:
    text = str(value or "").strip()
    if not text:
        return []
    result: list[str] = []
    for token in text.replace("，", "/").replace("、", "/").replace(",", "/").split("/"):
        token = token.strip()
        if not token:
            continue
        if token not in AUX_MAP:
            raise ValueError(f"未知辅助核算类型：{token}")
        if AUX_MAP[token] not in result:
            result.append(AUX_MAP[token])
    return result


def export_accounts_xlsx(conn) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "会计科目"
    sheet.append(ACCOUNT_HEADERS)
    _style_header(sheet, len(ACCOUNT_HEADERS))
    for item in svc.list_accounts(conn, active_only=False):
        sheet.append(
            [
                item["code"], item["name"], item["parent_code"] or "", CATEGORY_LABEL[item["category"]],
                "借" if item["direction"] == 1 else "贷", "/".join(AUX_LABEL[value] for value in item["aux_types"]),
                "启用" if item["is_active"] else "停用",
            ]
        )
    for col, width in zip("ABCDEFG", (15, 28, 15, 14, 10, 20, 12)):
        sheet.column_dimensions[col].width = width
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


def import_accounts_xlsx(conn, data: bytes) -> dict[str, int]:
    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        sheet = workbook.active
        rows = list(sheet.iter_rows(values_only=True))
        workbook.close()
    except Exception as exc:
        raise AccountingError("IMPORT_FAILED", "无法读取科目 Excel 文件") from exc
    if not rows:
        raise AccountingError("IMPORT_FAILED", "科目 Excel 文件为空")
    mapping = _header_map(list(rows[0]), ACCOUNT_HEADERS, "科目 Excel")
    existing = {item["code"]: item for item in svc.list_accounts(conn, active_only=False)}
    to_create: list[dict[str, Any]] = []
    to_update: list[tuple[str, dict[str, Any]]] = []
    errors: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row_no, row in enumerate(rows[1:], start=2):
        if not any(str(value or "").strip() for value in row):
            continue
        try:
            code = str(row[mapping["科目编码"]] or "").strip()
            if not (4 <= len(code) <= 12 and code.isdigit()):
                raise ValueError("科目编码必须是 4-12 位数字")
            if code in seen:
                raise ValueError("科目编码在文件中重复")
            seen.add(code)
            name = str(row[mapping["科目名称"]] or "").strip()
            if not name:
                raise ValueError("科目名称不能为空")
            parent = str(row[mapping["上级科目编码"]] or "").strip() or None
            category_token = str(row[mapping["类别"]] or "").strip()
            if category_token not in CATEGORY_MAP:
                raise ValueError(f"未知科目类别：{category_token}")
            category = CATEGORY_MAP[category_token]
            direction_token = str(row[mapping["方向"]] or "借").strip()
            if direction_token not in ("借", "贷", "1", "-1"):
                raise ValueError("方向只能填借或贷")
            direction = 1 if direction_token in ("借", "1") else -1
            aux_types = _parse_aux(row[mapping["辅助核算"]])
            active = _parse_active(row[mapping["启用状态"]])
            current = existing.get(code)
            if current:
                if (current["parent_code"] or None) != parent or current["category"] != category or current["direction"] != direction:
                    raise ValueError("已存在科目不能通过 Excel 修改上级、类别或方向")
                changes = {"name": name, "aux_types": aux_types, "is_active": active}
                if any(current[key] != value for key, value in changes.items()):
                    to_update.append((code, changes))
            else:
                to_create.append({"code": code, "name": name, "parent_code": parent, "category": category, "direction": direction, "aux_types": aux_types, "is_active": active})
        except (ValueError, KeyError, IndexError) as exc:
            errors.append({"row": row_no, "message": str(exc)})
    if errors:
        raise AccountingError("IMPORT_FAILED", "科目 Excel 存在错误，未导入任何数据", {"errors": errors[:50]})
    created = updated = skipped = 0
    # Pre-create in code order so parent rows appear before children.
    for payload in sorted(to_create, key=lambda item: (len(item["code"]), item["code"])):
        svc.create_account(conn, payload)
        created += 1
    for code, changes in to_update:
        svc.update_account(conn, code, changes)
        updated += 1
    skipped = len(seen) - created - updated
    return {"created": created, "updated": updated, "skipped": skipped}


def export_vouchers_xlsx(conn, period: str, status: str | None = None) -> bytes:
    validate_period(period)
    rows = svc.rows(
        conn,
        """
        SELECT v.voucher_date, v.voucher_word, v.voucher_no, v.prepared_by, vl.line_no, vl.summary,
               vl.account_code, vl.aux_item_id, vl.debit_cents, vl.credit_cents, vl.cash_flow_code, v.status
        FROM voucher_lines vl JOIN vouchers v ON v.id = vl.voucher_id
        WHERE v.period = ? [STATUS] ORDER BY v.voucher_date, v.voucher_word, v.voucher_no, vl.line_no, vl.id
        """.replace("[STATUS]", "AND v.status = ?" if status else ""),
        (period, status) if status else (period,),
    )
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "凭证分录"
    sheet.append(VOUCHER_HEADERS)
    _style_header(sheet, len(VOUCHER_HEADERS))
    for row in rows:
        sheet.append(
            [
                row["voucher_date"], row["voucher_word"], row["voucher_no"], row["prepared_by"], row["line_no"], row["summary"],
                row["account_code"], row["aux_item_id"], Decimal(row["debit_cents"]) / Decimal(100),
                Decimal(row["credit_cents"]) / Decimal(100), row["cash_flow_code"],
            ]
        )
    for col, width in zip("ABCDEFGHIJK", (13, 9, 9, 12, 7, 28, 12, 12, 15, 15, 16)):
        sheet.column_dimensions[col].width = width
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


def import_vouchers_xlsx(conn, data: bytes) -> dict[str, int]:
    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        sheet = workbook.active
        rows = list(sheet.iter_rows(values_only=True))
        workbook.close()
    except Exception as exc:
        raise AccountingError("IMPORT_FAILED", "无法读取凭证 Excel 文件") from exc
    if not rows:
        raise AccountingError("IMPORT_FAILED", "凭证 Excel 文件为空")
    mapping = _header_map(list(rows[0]), VOUCHER_HEADERS, "凭证 Excel")
    groups: dict[tuple[str, str, int, str], list[dict[str, Any]]] = defaultdict(list)
    errors: list[dict[str, Any]] = []
    for row_no, row in enumerate(rows[1:], start=2):
        if not any(str(value or "").strip() for value in row):
            continue
        try:
            date_value = str(row[mapping["凭证日期"]] or "").strip()[:10]
            word = str(row[mapping["凭证字"]] or "记").strip()
            number = int(row[mapping["凭证号"]])
            prepared_by = str(row[mapping["制单人"]] or "导入").strip()
            line_no = int(row[mapping["行号"]])
            summary = str(row[mapping["摘要"]] or "").strip()
            account_code = str(row[mapping["科目编码"]] or "").strip()
            aux_raw = row[mapping["辅助核算ID"]]
            aux_id = int(aux_raw) if aux_raw not in (None, "") else None
            debit = _parse_cents(row[mapping["借方金额(元)"]])
            credit = _parse_cents(row[mapping["贷方金额(元)"]])
            cash_code = str(row[mapping["现金流量项目编码"]] or "").strip() or None
            groups[(date_value, word, number, prepared_by)].append(
                {"line_no": line_no, "summary": summary, "account_code": account_code, "aux_item_id": aux_id, "debit_cents": debit, "credit_cents": credit, "cash_flow_code": cash_code}
            )
        except (ValueError, KeyError, IndexError) as exc:
            errors.append({"row": row_no, "message": str(exc)})
    if errors:
        raise AccountingError("IMPORT_FAILED", "凭证 Excel 存在错误，未导入任何数据", {"errors": errors[:50]})
    prepared: list[dict[str, Any]] = []
    for (date_value, word, number, prepared_by), lines in groups.items():
        lines_sorted = sorted(lines, key=lambda item: item["line_no"])
        if [item["line_no"] for item in lines_sorted] != list(range(1, len(lines_sorted) + 1)):
            raise AccountingError("IMPORT_FAILED", f"凭证 {date_value} {word}-{number} 的行号必须从 1 连续递增")
        prepared.append(
            {
                "voucher_date": date_value,
                "voucher_word": word,
                "voucher_no": number,
                "prepared_by": prepared_by,
                "lines": [{key: value for key, value in line.items() if key != "line_no"} for line in lines_sorted],
            }
        )
    prepared.sort(key=lambda item: (item["voucher_date"], item["voucher_word"], item["voucher_no"]))
    # Pre-validate all vouchers before the single transaction, then insert atomically.
    for payload in prepared:
        svc._validate_voucher_payload(conn, payload)
    with transaction(conn):
        for payload in prepared:
            svc._insert_voucher_tx(conn, payload, source="MANUAL", actor=payload["prepared_by"])
    return {"created": len(prepared), "updated": 0, "skipped": 0}
