from __future__ import annotations

import csv
import io
import zipfile
from decimal import Decimal
from typing import Any, Iterable

from app.domain.accounting_engine.engine import AccountingError, validate_period
from app.services import accounting as svc
from app.services import books as book_svc
from app.services import customers as customer_svc


def _yuan(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    absolute = abs(int(cents))
    value = Decimal(absolute) / Decimal(100)
    return f"{sign}{value:.2f}"


def _csv_bytes(headers: list[str], records: Iterable[list[Any]]) -> bytes:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(headers)
    for record in records:
        writer.writerow(record)
    # UTF-8 BOM keeps Chinese headers readable in Excel while remaining valid CSV.
    return buffer.getvalue().encode("utf-8-sig")


def _report_csv(conn, report_id: str, period: str) -> bytes:
    report = book_svc.get_report(conn, report_id, period)
    rows = []
    for row in report["rows"]:
        rows.append(
            [
                row["line_no"],
                row["label"],
                row["primary_cents"],
                _yuan(row["primary_cents"]),
                row["secondary_cents"],
                _yuan(row["secondary_cents"]),
            ]
        )
    return _csv_bytes(
        ["行次", "项目", report["primary_heading"] + "(分)", report["primary_heading"] + "(元)", report["secondary_heading"] + "(分)", report["secondary_heading"] + "(元)"],
        rows,
    )


def _accounts_csv(conn) -> bytes:
    labels = {"ASSET": "资产", "LIABILITY": "负债", "EQUITY": "所有者权益", "COST": "成本", "PROFIT_LOSS": "损益"}
    aux_labels = {"customer": "客户", "supplier": "供应商", "department": "部门", "project": "项目"}
    records = []
    for item in svc.list_accounts(conn, active_only=False):
        records.append(
            [
                item["code"],
                item["name"],
                item["parent_code"] or "",
                labels.get(item["category"], item["category"]),
                "借" if item["direction"] == 1 else "贷",
                "是" if item["is_leaf"] else "否",
                "/".join(aux_labels.get(value, value) for value in item["aux_types"]),
                "启用" if item["is_active"] else "停用",
            ]
        )
    return _csv_bytes(["科目编码", "科目名称", "上级科目编码", "类别", "余额方向", "是否末级", "辅助核算", "启用状态"], records)


def _aux_csv(conn) -> bytes:
    labels = {"customer": "客户", "supplier": "供应商", "department": "部门", "project": "项目"}
    records = [
        [item["id"], item["aux_type"], labels.get(item["aux_type"], item["aux_type"]), item["code"], item["name"], "启用" if item["is_active"] else "停用"]
        for item in svc.list_aux_items(conn, active_only=False)
    ]
    return _csv_bytes(["辅助核算ID", "类型编码", "类型", "编码", "名称", "启用状态"], records)


def _opening_csv(conn, period: str) -> bytes:
    view = svc.get_opening_balances(conn, int(period[:4]))
    accounts = {item["code"]: item for item in svc.list_accounts(conn, active_only=False)}
    aux = svc.aux_item_map(conn)
    records = []
    for item in view["items"]:
        account = accounts.get(item["account_code"], {})
        aux_item = aux.get(item["aux_item_id"]) if item["aux_item_id"] else None
        records.append(
            [
                view["fiscal_year"],
                item["account_code"],
                account.get("name", ""),
                item["aux_item_id"] or "",
                aux_item["name"] if aux_item else "",
                item["opening_cents"],
                _yuan(item["opening_cents"]),
            ]
        )
    return _csv_bytes(["会计年度", "科目编码", "科目名称", "辅助核算ID", "辅助核算名称", "期初余额(分)", "期初余额(元)"], records)


def _vouchers_csv(conn, period: str) -> bytes:
    page = svc.list_vouchers(conn, period=period, page=1, page_size=100_000)
    status_labels = {"DRAFT": "草稿", "AUDITED": "已审核", "POSTED": "已记账"}
    records = [
        [
            item["id"],
            item["voucher_date"],
            item["voucher_word"],
            item["voucher_no"],
            status_labels.get(item["status"], item["status"]),
            item["prepared_by"],
            item["audited_by"] or "",
            item["posted_at"] or "",
            item["summary"],
            item["line_count"],
            item["debit_total_cents"],
            _yuan(item["debit_total_cents"]),
            item["credit_total_cents"],
            _yuan(item["credit_total_cents"]),
        ]
        for item in page["items"]
    ]
    return _csv_bytes(
        ["凭证ID", "凭证日期", "凭证字", "凭证号", "状态", "制单人", "审核人", "过账时间", "摘要", "分录数", "借方合计(分)", "借方合计(元)", "贷方合计(分)", "贷方合计(元)"],
        records,
    )


def _voucher_lines_csv(conn, period: str) -> bytes:
    query_rows = svc.rows(
        conn,
        """
        SELECT v.voucher_date, v.voucher_word, v.voucher_no, v.status, vl.line_no, vl.summary,
               vl.account_code, a.name AS account_name, vl.aux_item_id, ai.name AS aux_name,
               vl.debit_cents, vl.credit_cents, vl.cash_flow_code
        FROM voucher_lines vl JOIN vouchers v ON v.id = vl.voucher_id
        JOIN accounts a ON a.code = vl.account_code
        LEFT JOIN aux_items ai ON ai.id = vl.aux_item_id
        WHERE v.period = ? ORDER BY v.voucher_date, v.voucher_word, v.voucher_no, vl.line_no, vl.id
        """,
        (period,),
    )
    status_labels = {"DRAFT": "草稿", "AUDITED": "已审核", "POSTED": "已记账"}
    records = [
        [
            row["voucher_date"], row["voucher_word"], row["voucher_no"], status_labels.get(row["status"], row["status"]),
            row["line_no"], row["summary"], row["account_code"], row["account_name"], row["aux_item_id"] or "",
            row["aux_name"] or "", row["debit_cents"], _yuan(row["debit_cents"]), row["credit_cents"],
            _yuan(row["credit_cents"]), row["cash_flow_code"] or "",
        ]
        for row in query_rows
    ]
    return _csv_bytes(
        ["凭证日期", "凭证字", "凭证号", "状态", "行号", "摘要", "科目编码", "科目名称", "辅助核算ID", "辅助核算名称", "借方(分)", "借方(元)", "贷方(分)", "贷方(元)", "现金流量项目编码"],
        records,
    )


def _customer_companies_csv(conn) -> bytes:
    page = customer_svc.list_customer_companies(conn, active_only=False, page=1, page_size=100_000)
    labels = {"SETTLED": "已结清", "CUSTOMER_OWES": "客户欠款", "WE_OWE": "我方欠款", "BOTH": "双向欠款"}
    records = []
    for item in page["items"]:
        totals = item["lifetime_totals"]
        records.append(
            [
                item["id"], item["code"], item["name"], item["contact_name"], item["phone"], "启用" if item["is_active"] else "停用",
                totals["continuous_total_cents"], _yuan(totals["continuous_total_cents"]), totals["total_sales_cents"],
                _yuan(totals["total_sales_cents"]), totals["total_purchases_cents"], _yuan(totals["total_purchases_cents"]),
                totals["total_freight_cents"], _yuan(totals["total_freight_cents"]), totals["total_cost_cents"],
                _yuan(totals["total_cost_cents"]), totals["total_profit_cents"], _yuan(totals["total_profit_cents"]),
                totals["total_cash_in_cents"], _yuan(totals["total_cash_in_cents"]), totals["total_cash_out_cents"],
                _yuan(totals["total_cash_out_cents"]), totals["receivable_cents"], _yuan(totals["receivable_cents"]),
                totals["payable_cents"], _yuan(totals["payable_cents"]), labels.get(totals["debt_status"], totals["debt_status"]),
            ]
        )
    return _csv_bytes(
        ["客户ID", "客户编码", "客户公司名称", "联系人", "电话", "启用状态", "持续总额(分)", "持续总额(元)", "累计销售(分)", "累计销售(元)",
         "累计采购(分)", "累计采购(元)", "累计运输费(分)", "累计运输费(元)", "累计销售成本(分)", "累计销售成本(元)", "累计利润(分)", "累计利润(元)",
         "累计资金流入(分)", "累计资金流入(元)", "累计资金流出(分)", "累计资金流出(元)", "应收余额(分)", "应收余额(元)", "应付余额(分)", "应付余额(元)", "欠款状态"],
        records,
    )


def _customer_trades_csv(conn, period: str) -> bytes:
    year = int(period[:4])
    query_rows = svc.rows(
        conn,
        """
        SELECT t.*, a.code AS customer_code, a.name AS customer_name
        FROM customer_trades t JOIN aux_items a ON a.id = t.customer_id
        WHERE t.fiscal_year = ? ORDER BY t.trade_date, t.id
        """,
        (year,),
    )
    records = [
        [row["id"], row["customer_code"], row["customer_name"], row["trade_date"], "买入" if row["trade_type"] == "BUY" else "卖出",
         row["product_code"], row["product_name"], row["unit"], row["quantity"], row["unit_price_cents"], _yuan(row["unit_price_cents"]),
         row["total_amount_cents"], _yuan(row["total_amount_cents"]), row["freight_cents"], _yuan(row["freight_cents"]),
         row["cost_cents"], _yuan(row["cost_cents"]), row["profit_cents"], _yuan(row["profit_cents"]), row["note"]]
        for row in query_rows
    ]
    return _csv_bytes(
        ["交易ID", "客户编码", "客户公司", "交易日期", "类型", "产品编码", "产品名称", "单位", "数量", "交易单价(分)", "交易单价(元)", "交易总额(分)", "交易总额(元)", "运输费(分)", "运输费(元)", "销售成本(分)", "销售成本(元)", "利润额(分)", "利润额(元)", "备注"],
        records,
    )


def _customer_cashflows_csv(conn, period: str) -> bytes:
    year = int(period[:4])
    query_rows = svc.rows(
        conn,
        """
        SELECT f.*, a.code AS customer_code, a.name AS customer_name
        FROM customer_cash_flows f JOIN aux_items a ON a.id = f.customer_id
        WHERE f.fiscal_year = ? ORDER BY f.flow_date, f.id
        """,
        (year,),
    )
    type_labels = {"PAYMENT": "货款", "REFUND": "退款", "ADJUSTMENT": "调整", "OTHER": "其他"}
    records = [
        [row["id"], row["customer_code"], row["customer_name"], row["flow_date"], "资金流入" if row["direction"] == "IN" else "资金流出",
         row["amount_cents"], _yuan(row["amount_cents"]), type_labels.get(row["flow_type"], row["flow_type"]), row["trade_id"] or "", row["note"]]
        for row in query_rows
    ]
    return _csv_bytes(["流水ID", "客户编码", "客户公司", "发生日期", "方向", "金额(分)", "金额(元)", "类型", "关联交易ID", "备注"], records)


def _account_balances_csv(conn, period: str) -> bytes:
    page = book_svc.account_balances(conn, period, include_zero=True, page=1, page_size=100_000)
    records = []
    for row in page["items"]:
        records.append(
            [row["account_code"], row["account_name"], row["category"], "借" if row["direction"] == 1 else "贷"]
            + [value for key in ("opening_debit_cents", "opening_credit_cents", "period_debit_cents", "period_credit_cents", "closing_debit_cents", "closing_credit_cents") for value in (row[key], _yuan(row[key]))]
        )
    return _csv_bytes(
        ["科目编码", "科目名称", "类别", "方向", "期初借方(分)", "期初借方(元)", "期初贷方(分)", "期初贷方(元)", "本期借方(分)", "本期借方(元)", "本期贷方(分)", "本期贷方(元)", "期末借方(分)", "期末借方(元)", "期末贷方(分)", "期末贷方(元)"],
        records,
    )


def _journal_csv(conn, period: str) -> bytes:
    page = book_svc.journal(conn, period, page=1, page_size=100_000)
    records = [
        [row["voucher_date"], row["voucher_word"], row["voucher_no"], row["line_no"], row["summary"], row["account_code"], row["account_name"],
         row["aux_item_name"] or "", row["debit_cents"], _yuan(row["debit_cents"]), row["credit_cents"], _yuan(row["credit_cents"]), row["cash_flow_code"] or ""]
        for row in page["items"]
    ]
    return _csv_bytes(
        ["凭证日期", "凭证字", "凭证号", "行号", "摘要", "科目编码", "科目名称", "辅助核算名称", "借方(分)", "借方(元)", "贷方(分)", "贷方(元)", "现金流量项目编码"],
        records,
    )


CSV_DATASETS: dict[str, tuple[str, Any]] = {
    "accounts": ("科目表.csv", lambda conn, period: _accounts_csv(conn)),
    "aux_items": ("辅助核算档案.csv", lambda conn, period: _aux_csv(conn)),
    "opening_balances": ("年度期初余额.csv", _opening_csv),
    "vouchers": ("凭证列表.csv", _vouchers_csv),
    "voucher_lines": ("凭证分录.csv", _voucher_lines_csv),
    "account_balances": ("科目余额表.csv", _account_balances_csv),
    "journal": ("序时账.csv", _journal_csv),
    "customers": ("客户公司.csv", lambda conn, period: _customer_companies_csv(conn)),
    "customer_trades": ("客户交易.csv", _customer_trades_csv),
    "customer_cashflows": ("客户资金流水.csv", _customer_cashflows_csv),
    "balance_sheet": ("资产负债表.csv", lambda conn, period: _report_csv(conn, "balance_sheet", period)),
    "income_statement": ("利润表.csv", lambda conn, period: _report_csv(conn, "income_statement", period)),
    "cash_flow_statement": ("现金流量表.csv", lambda conn, period: _report_csv(conn, "cash_flow_statement", period)),
}


def csv_dataset(conn, period: str, dataset: str) -> tuple[str, bytes]:
    validate_period(period)
    if dataset not in CSV_DATASETS:
        raise AccountingError("CSV_DATASET_NOT_FOUND", f"CSV 数据集 {dataset} 不存在", status_code=404)
    filename, builder = CSV_DATASETS[dataset]
    return filename, builder(conn, period)


def csv_bundle_zip(conn, ledger_id: str, period: str) -> bytes:
    validate_period(period)
    buffer = io.BytesIO()
    folder = f"衡账CSV导出_{period}"
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for dataset, (filename, builder) in CSV_DATASETS.items():
            archive.writestr(f"{folder}/{filename}", builder(conn, period))
        info = f"账套ID：{ledger_id}\r\n导出期间：{period}\r\n数据集：{len(CSV_DATASETS)}\r\n金额单位：分（同时提供元文本列）\r\n编码：UTF-8 BOM\r\n"
        archive.writestr(f"{folder}/导出说明.txt", info.encode("utf-8-sig"))
    return buffer.getvalue()
