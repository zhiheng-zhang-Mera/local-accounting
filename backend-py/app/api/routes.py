from __future__ import annotations

from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Body, Depends, File, Form, Query, UploadFile
from fastapi.responses import FileResponse, Response

from app.api import schemas
from app.api.deps import LEDGER_MANAGER, get_ledger_conn, get_manager
from app.services import accounting as svc
from app.services import banking as bank_svc
from app.services import books as book_svc
from app.services import closing as closing_svc
from app.services import customers as customer_svc
from app.services import excel_io as excel_svc
from app.services import exports as export_svc
from app.services import operations as ops_svc
from app.services.ledger_manager import LedgerManager

router = APIRouter(prefix="/api/v1")
Conn = Annotated[Any, Depends(get_ledger_conn)]
Manager = Annotated[LedgerManager, Depends(get_manager)]

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _content_disposition(filename: str) -> str:
    return f"attachment; filename*=UTF-8''{quote(filename)}"


# ------------------------------ ledgers ------------------------------
@router.get("/ledgers")
def list_ledgers(manager: Manager):
    return manager.list_ledgers()


@router.post("/ledgers", status_code=201)
def create_ledger(payload: schemas.LedgerCreate, manager: Manager):
    return manager.create_ledger(payload.name, payload.company_name)


@router.post("/ledgers/restore", status_code=201)
async def restore_ledger(manager: Manager, file: UploadFile = File(...), name: str | None = Form(default=None)):
    data = await file.read()
    if len(data) > 200 * 1024 * 1024:
        from app.domain.accounting_engine.engine import AccountingError

        raise AccountingError("BACKUP_INVALID", "备份文件不能超过 200 MB")
    return ops_svc.restore_backup_zip(manager, data, name=name)


@router.get("/ledgers/{ledger_id}")
def get_ledger(ledger_id: str, manager: Manager):
    return manager.get_ledger(ledger_id)


@router.patch("/ledgers/{ledger_id}")
def update_ledger(ledger_id: str, payload: schemas.LedgerUpdate, manager: Manager):
    return manager.update_ledger(ledger_id, payload.model_dump(exclude_unset=True))


# --------------------------- master data -----------------------------
@router.get("/ledgers/{ledger_id}/accounts")
def list_accounts(conn: Conn, category: str | None = None, active_only: bool = True):
    return svc.list_accounts(conn, category, active_only)


@router.post("/ledgers/{ledger_id}/accounts", status_code=201)
def create_account(payload: schemas.AccountCreate, conn: Conn):
    return svc.create_account(conn, payload.model_dump())


@router.get("/ledgers/{ledger_id}/accounts/export")
def export_accounts(conn: Conn):
    data = excel_svc.export_accounts_xlsx(conn)
    return Response(content=data, media_type=XLSX, headers={"Content-Disposition": _content_disposition("会计科目.xlsx")})


@router.post("/ledgers/{ledger_id}/accounts/import")
async def import_accounts(conn: Conn, file: UploadFile = File(...)):
    return excel_svc.import_accounts_xlsx(conn, await file.read())


@router.get("/ledgers/{ledger_id}/accounts/{account_code}")
def get_account(account_code: str, conn: Conn):
    return svc.get_account(conn, account_code)


@router.patch("/ledgers/{ledger_id}/accounts/{account_code}")
def update_account(account_code: str, payload: schemas.AccountUpdate, conn: Conn):
    return svc.update_account(conn, account_code, payload.model_dump(exclude_unset=True))


@router.get("/ledgers/{ledger_id}/aux-items")
def list_aux(conn: Conn, aux_type: str | None = None, active_only: bool = True):
    return svc.list_aux_items(conn, aux_type, active_only)


@router.post("/ledgers/{ledger_id}/aux-items", status_code=201)
def create_aux(payload: schemas.AuxItemCreate, conn: Conn):
    return svc.create_aux_item(conn, payload.model_dump())


@router.patch("/ledgers/{ledger_id}/aux-items/{aux_item_id}")
def update_aux(aux_item_id: int, payload: schemas.AuxItemUpdate, conn: Conn):
    return svc.update_aux_item(conn, aux_item_id, payload.model_dump(exclude_unset=True))


@router.get("/ledgers/{ledger_id}/opening-balances")
def get_opening(conn: Conn, fiscal_year: int = Query(ge=2000, le=9999)):
    return svc.get_opening_balances(conn, fiscal_year)


@router.put("/ledgers/{ledger_id}/opening-balances")
def put_opening(payload: schemas.OpeningReplace, conn: Conn):
    return svc.replace_opening_balances(conn, payload.model_dump())


@router.get("/ledgers/{ledger_id}/opening-balances/monthly")
def get_monthly_opening(period: str, conn: Conn):
    return svc.get_monthly_opening(conn, period)


@router.post("/ledgers/{ledger_id}/opening-balances/monthly/rebuild")
def rebuild_monthly_opening(payload: schemas.PeriodRequest, conn: Conn):
    return svc.rebuild_monthly_opening(conn, payload.period)


@router.get("/ledgers/{ledger_id}/periods")
def list_periods(conn: Conn):
    return svc.list_periods(conn)


@router.post("/ledgers/{ledger_id}/periods/{period}/carry-forward-profit", status_code=201)
def carry_forward(period: str, payload: schemas.CarryForwardRequest, conn: Conn):
    return closing_svc.carry_forward_profit(conn, period, payload.model_dump())


@router.post("/ledgers/{ledger_id}/periods/{period}/close")
def close_period(period: str, conn: Conn, payload: schemas.ActorRequest | None = Body(default=None)):
    return closing_svc.close_period(conn, period, payload.actor if payload else "system")


@router.post("/ledgers/{ledger_id}/periods/{period}/reopen")
def reopen_period(period: str, conn: Conn, payload: schemas.ActorRequest | None = Body(default=None)):
    return closing_svc.reopen_period(conn, period, payload.actor if payload else "system")


@router.get("/ledgers/{ledger_id}/cash-flow-items")
def list_cash_flow_items(conn: Conn):
    return svc.rows(conn, "SELECT code, name, category, direction, sort_order FROM cash_flow_items ORDER BY sort_order")


# ------------------------------ vouchers -----------------------------
@router.get("/ledgers/{ledger_id}/vouchers/next-number")
def next_number(period: str, conn: Conn, voucher_word: str = "记"):
    return svc.next_voucher_number(conn, period, voucher_word)


@router.get("/ledgers/{ledger_id}/vouchers")
def list_vouchers(
    conn: Conn,
    period: str | None = None,
    status: str | None = None,
    voucher_word: str | None = None,
    keyword: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=500),
):
    return svc.list_vouchers(
        conn,
        period=period,
        status=status,
        voucher_word=voucher_word,
        keyword=keyword,
        page=page,
        page_size=page_size,
    )


@router.post("/ledgers/{ledger_id}/vouchers", status_code=201)
def create_voucher(payload: schemas.VoucherCreate, conn: Conn):
    return svc.create_voucher(conn, payload.model_dump())


@router.get("/ledgers/{ledger_id}/vouchers/export")
def export_vouchers(conn: Conn, period: str, status: str | None = None):
    data = excel_svc.export_vouchers_xlsx(conn, period, status)
    return Response(content=data, media_type=XLSX, headers={"Content-Disposition": _content_disposition(f"凭证分录-{period}.xlsx")})


@router.post("/ledgers/{ledger_id}/vouchers/import", status_code=201)
async def import_vouchers(conn: Conn, file: UploadFile = File(...)):
    return excel_svc.import_vouchers_xlsx(conn, await file.read())


@router.get("/ledgers/{ledger_id}/vouchers/{voucher_id}")
def get_voucher(voucher_id: int, conn: Conn):
    return svc.get_voucher(conn, voucher_id)


@router.put("/ledgers/{ledger_id}/vouchers/{voucher_id}")
def update_voucher(voucher_id: int, payload: schemas.VoucherUpdate, conn: Conn):
    return svc.update_voucher(conn, voucher_id, payload.model_dump())


@router.delete("/ledgers/{ledger_id}/vouchers/{voucher_id}", status_code=204)
def delete_voucher(voucher_id: int, conn: Conn):
    svc.delete_voucher(conn, voucher_id)
    return Response(status_code=204)


@router.post("/ledgers/{ledger_id}/vouchers/{voucher_id}/audit")
def audit_voucher(voucher_id: int, payload: schemas.ActorRequest, conn: Conn):
    return svc.audit_voucher(conn, voucher_id, payload.actor)


@router.post("/ledgers/{ledger_id}/vouchers/{voucher_id}/unaudit")
def unaudit_voucher(voucher_id: int, payload: schemas.ActorRequest, conn: Conn):
    return svc.unaudit_voucher(conn, voucher_id, payload.actor)


@router.post("/ledgers/{ledger_id}/vouchers/{voucher_id}/post")
def post_voucher(voucher_id: int, payload: schemas.ActorRequest, conn: Conn):
    return svc.post_voucher(conn, voucher_id, payload.actor)


@router.post("/ledgers/{ledger_id}/vouchers/{voucher_id}/reverse", status_code=201)
def reverse_voucher(voucher_id: int, payload: schemas.VoucherReverseRequest, conn: Conn):
    return svc.reverse_voucher(conn, voucher_id, payload.model_dump())


@router.get("/ledgers/{ledger_id}/vouchers/{voucher_id}/attachments")
def list_attachments(voucher_id: int, conn: Conn):
    return ops_svc.list_attachments(conn, LEDGER_MANAGER, _ledger_id(conn), voucher_id)


@router.post("/ledgers/{ledger_id}/vouchers/{voucher_id}/attachments", status_code=201)
async def upload_attachment(voucher_id: int, conn: Conn, file: UploadFile = File(...)):
    data = await file.read()
    if len(data) > 20 * 1024 * 1024:
        from app.domain.accounting_engine.engine import AccountingError

        raise AccountingError("ATTACHMENT_TOO_LARGE", "附件不能超过 20 MB")
    return ops_svc.save_attachment(conn, LEDGER_MANAGER, _ledger_id(conn), voucher_id, file.filename or "", data)


@router.get("/ledgers/{ledger_id}/vouchers/{voucher_id}/attachments/{file_name}")
def download_attachment(voucher_id: int, file_name: str, conn: Conn):
    voucher = svc._voucher_summary(conn, voucher_id)
    path = ops_svc.get_attachment_file(LEDGER_MANAGER, _ledger_id(conn), voucher["period"], voucher_id, file_name)
    return FileResponse(path)


@router.delete("/ledgers/{ledger_id}/vouchers/{voucher_id}/attachments/{file_name}", status_code=204)
def delete_attachment(voucher_id: int, file_name: str, conn: Conn):
    ops_svc.delete_attachment(conn, LEDGER_MANAGER, _ledger_id(conn), voucher_id, file_name)
    return Response(status_code=204)


def _ledger_id(conn) -> str:
    # SQLite does not expose the path portably across drivers; caller's manager
    # resolves registry by connection PRAGMA database_list instead.
    for row in conn.execute("PRAGMA database_list").fetchall():
        if row["name"] == "main":
            return row["file"].replace("\\", "/").split("/")[-1].replace(".db", "")
    raise RuntimeError("ledger database path unavailable")


# ------------------------------ templates ----------------------------
@router.get("/ledgers/{ledger_id}/voucher-templates")
def list_templates(conn: Conn):
    return svc.list_templates(conn)


@router.post("/ledgers/{ledger_id}/voucher-templates", status_code=201)
def create_template(payload: schemas.TemplateCreate, conn: Conn):
    return svc.create_template(conn, payload.model_dump())


@router.get("/ledgers/{ledger_id}/voucher-templates/{template_id}")
def get_template(template_id: int, conn: Conn):
    return svc.get_template(conn, template_id)


@router.put("/ledgers/{ledger_id}/voucher-templates/{template_id}")
def update_template(template_id: int, payload: schemas.TemplateUpdate, conn: Conn):
    return svc.update_template(conn, template_id, payload.model_dump())


@router.delete("/ledgers/{ledger_id}/voucher-templates/{template_id}", status_code=204)
def delete_template(template_id: int, conn: Conn):
    svc.delete_template(conn, template_id)
    return Response(status_code=204)


# -------------------------------- reports ----------------------------
@router.get("/ledgers/{ledger_id}/reports/balance-sheet")
def balance_sheet(period: str, conn: Conn):
    return book_svc.get_report(conn, "balance_sheet", period)


@router.get("/ledgers/{ledger_id}/reports/income-statement")
def income_statement(period: str, conn: Conn):
    return book_svc.get_report(conn, "income_statement", period)


@router.get("/ledgers/{ledger_id}/reports/cash-flow-statement")
def cash_flow_statement(period: str, conn: Conn):
    return book_svc.get_report(conn, "cash_flow_statement", period)


@router.get("/ledgers/{ledger_id}/reports/{report_type}/export")
def export_report(report_type: str, period: str, conn: Conn):
    normalized = report_type.replace("-", "_")
    if normalized not in ("balance_sheet", "income_statement", "cash_flow_statement"):
        from app.domain.accounting_engine.engine import AccountingError

        raise AccountingError("REPORT_NOT_FOUND", f"报表 {report_type} 不存在", status_code=404)
    data = book_svc.export_report_xlsx(conn, normalized, period)
    return Response(content=data, media_type=XLSX, headers={"Content-Disposition": _content_disposition(f"report-{period}.xlsx")})


# -------------------------------- books ------------------------------
@router.get("/ledgers/{ledger_id}/books/account-balances")
def account_balances(
    period: str,
    conn: Conn,
    include_zero: bool = False,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=500),
):
    return book_svc.account_balances(conn, period, include_zero=include_zero, page=page, page_size=page_size)


@router.get("/ledgers/{ledger_id}/books/general-ledger")
def general_ledger(account_code: str, from_period: str, to_period: str, conn: Conn):
    return book_svc.general_ledger(conn, account_code, from_period, to_period)


@router.get("/ledgers/{ledger_id}/books/detail-ledger")
def detail_ledger(
    account_code: str,
    period: str,
    conn: Conn,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=500),
):
    return book_svc.detail_ledger(conn, account_code, period, page=page, page_size=page_size)


@router.get("/ledgers/{ledger_id}/books/journal")
def journal(
    period: str,
    conn: Conn,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=500),
):
    return book_svc.journal(conn, period, page=page, page_size=page_size)


@router.get("/ledgers/{ledger_id}/books/aux-balances")
def aux_balances(
    period: str,
    conn: Conn,
    aux_type: str | None = None,
    account_code: str | None = None,
    include_zero: bool = False,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=500),
):
    return book_svc.aux_balances(conn, period, aux_type=aux_type, account_code=account_code, include_zero=include_zero, page=page, page_size=page_size)


@router.get("/ledgers/{ledger_id}/books/aux-detail")
def aux_detail(
    aux_item_id: int,
    account_code: str,
    period: str,
    conn: Conn,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=500),
):
    return book_svc.detail_ledger(conn, account_code, period, aux_item_id=aux_item_id, page=page, page_size=page_size)


# --------------------------- customer ledger --------------------------
@router.get("/ledgers/{ledger_id}/customer-companies")
def list_customers(
    conn: Conn,
    keyword: str | None = None,
    active_only: bool = True,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=500),
):
    return customer_svc.list_customer_companies(conn, keyword=keyword, active_only=active_only, page=page, page_size=page_size)


@router.post("/ledgers/{ledger_id}/customer-companies", status_code=201)
def create_customer(payload: schemas.CustomerCompanyCreate, conn: Conn):
    return customer_svc.create_customer_company(conn, payload.model_dump())


@router.get("/ledgers/{ledger_id}/customer-companies/{customer_id}")
def get_customer(customer_id: int, conn: Conn):
    return customer_svc.get_customer_company(conn, customer_id)


@router.patch("/ledgers/{ledger_id}/customer-companies/{customer_id}")
def update_customer(customer_id: int, payload: schemas.CustomerCompanyUpdate, conn: Conn):
    return customer_svc.update_customer_company(conn, customer_id, payload.model_dump(exclude_unset=True))


@router.get("/ledgers/{ledger_id}/customer-companies/{customer_id}/summary")
def customer_summary(customer_id: int, fiscal_year: int, period: str, conn: Conn):
    return customer_svc.get_customer_summary(conn, customer_id, fiscal_year, period)


@router.get("/ledgers/{ledger_id}/customer-companies/{customer_id}/trades")
def list_customer_trades(
    customer_id: int,
    conn: Conn,
    fiscal_year: int | None = None,
    period: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=500),
):
    return customer_svc.list_customer_trades(conn, customer_id, fiscal_year=fiscal_year, period=period, page=page, page_size=page_size)


@router.post("/ledgers/{ledger_id}/customer-companies/{customer_id}/trades", status_code=201)
def create_customer_trade(customer_id: int, payload: schemas.CustomerTradeCreate, conn: Conn):
    return customer_svc.create_customer_trade(conn, customer_id, payload.model_dump())


@router.patch("/ledgers/{ledger_id}/customer-companies/{customer_id}/trades/{trade_id}")
def update_customer_trade(customer_id: int, trade_id: int, payload: schemas.CustomerTradeUpdate, conn: Conn):
    return customer_svc.update_customer_trade(conn, customer_id, trade_id, payload.model_dump(exclude_unset=True))


@router.delete("/ledgers/{ledger_id}/customer-companies/{customer_id}/trades/{trade_id}", status_code=204)
def delete_customer_trade(customer_id: int, trade_id: int, conn: Conn):
    customer_svc.delete_customer_trade(conn, customer_id, trade_id)
    return Response(status_code=204)


@router.get("/ledgers/{ledger_id}/customer-companies/{customer_id}/cash-flows")
def list_customer_cash_flows(
    customer_id: int,
    conn: Conn,
    fiscal_year: int | None = None,
    period: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=500),
):
    return customer_svc.list_customer_cash_flows(conn, customer_id, fiscal_year=fiscal_year, period=period, page=page, page_size=page_size)


@router.post("/ledgers/{ledger_id}/customer-companies/{customer_id}/cash-flows", status_code=201)
def create_customer_cash_flow(customer_id: int, payload: schemas.CustomerCashFlowCreate, conn: Conn):
    return customer_svc.create_customer_cash_flow(conn, customer_id, payload.model_dump())


@router.patch("/ledgers/{ledger_id}/customer-companies/{customer_id}/cash-flows/{cash_flow_id}")
def update_customer_cash_flow(customer_id: int, cash_flow_id: int, payload: schemas.CustomerCashFlowUpdate, conn: Conn):
    return customer_svc.update_customer_cash_flow(conn, customer_id, cash_flow_id, payload.model_dump(exclude_unset=True))


@router.delete("/ledgers/{ledger_id}/customer-companies/{customer_id}/cash-flows/{cash_flow_id}", status_code=204)
def delete_customer_cash_flow(customer_id: int, cash_flow_id: int, conn: Conn):
    customer_svc.delete_customer_cash_flow(conn, customer_id, cash_flow_id)
    return Response(status_code=204)


# ----------------------------- banking -------------------------------
@router.post("/ledgers/{ledger_id}/bank-statements/import", status_code=201)
async def import_bank_statements(
    conn: Conn,
    account_code: str = Form(...),
    file: UploadFile = File(...),
):
    data = await file.read()
    if len(data) > 20 * 1024 * 1024:
        from app.domain.accounting_engine.engine import AccountingError

        raise AccountingError("BANK_IMPORT_INVALID", "银行流水文件不能超过 20 MB")
    return bank_svc.import_bank_statements(conn, file.filename or "bank-statements.csv", data, account_code)


@router.get("/ledgers/{ledger_id}/bank-statements")
def list_bank_statements(
    conn: Conn,
    account_code: str | None = None,
    import_batch_id: int | None = None,
    linked: str = "all",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=500),
):
    return bank_svc.list_bank_statements(
        conn,
        account_code=account_code,
        import_batch_id=import_batch_id,
        linked=linked,
        page=page,
        page_size=page_size,
    )


@router.post("/ledgers/{ledger_id}/bank-statements/generate-vouchers", status_code=201)
def generate_bank_vouchers(payload: schemas.GenerateBankVouchersRequest, conn: Conn):
    return bank_svc.generate_vouchers(conn, payload.model_dump())


# ----------------------------- operations ----------------------------
@router.get("/ledgers/{ledger_id}/exports/csv")
def export_csv_bundle(ledger_id: str, period: str, conn: Conn):
    data = export_svc.csv_bundle_zip(conn, ledger_id, period)
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": _content_disposition(f"衡账CSV批量导出-{period}.zip")},
    )


@router.get("/ledgers/{ledger_id}/exports/csv/{dataset}")
def export_csv_dataset(dataset: str, period: str, conn: Conn):
    filename, data = export_svc.csv_dataset(conn, period, dataset)
    return Response(
        content=data,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": _content_disposition(filename)},
    )


@router.get("/ledgers/{ledger_id}/audit-logs")
def audit_logs(
    conn: Conn,
    action: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=500),
):
    return ops_svc.list_audit_logs(conn, action=action, entity_type=entity_type, entity_id=entity_id, page=page, page_size=page_size)


@router.post("/ledgers/{ledger_id}/verify")
def verify_ledger(ledger_id: str, conn: Conn):
    return ops_svc.verify_ledger(conn, ledger_id)


@router.get("/ledgers/{ledger_id}/backup")
def export_backup(ledger_id: str, conn: Conn):
    data = ops_svc.export_backup_zip(conn, LEDGER_MANAGER, ledger_id)
    return Response(content=data, media_type="application/zip", headers={"Content-Disposition": _content_disposition(f"backup-{ledger_id}.zip")})
