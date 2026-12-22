from __future__ import annotations

import io
import zipfile

import pytest
from fastapi.testclient import TestClient

from app.api import deps, routes
from app.main import create_app
from app.services.ledger_manager import LedgerManager


@pytest.fixture
def client(tmp_path, monkeypatch):
    manager = LedgerManager(tmp_path / "data")
    monkeypatch.setattr(deps, "LEDGER_MANAGER", manager)
    monkeypatch.setattr(routes, "LEDGER_MANAGER", manager)
    with TestClient(create_app(tmp_path / "dist")) as test_client:
        yield test_client


def ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def setup_ledger(client) -> str:
    ledger = ok(
        client.post("/api/v1/ledgers", json={"name": "测试账套", "company_name": "衡账测试小微企业"}),
        201,
    )
    ledger_id = ledger["id"]
    base = f"/api/v1/ledgers/{ledger_id}"
    opening = ok(
        client.put(
            base + "/opening-balances",
            json={
                "fiscal_year": 2026,
                "items": [
                    {"account_code": "1001", "opening_cents": 100_000},
                    {"account_code": "100201", "opening_cents": 500_000},
                    {"account_code": "140501", "opening_cents": 60_000},
                    {"account_code": "3001", "opening_cents": 660_000},
                ],
            },
        )
    )
    assert opening["summary"]["balanced"] is True
    return ledger_id


def create_and_post(client, base: str, payload: dict) -> dict:
    voucher = ok(client.post(base + "/vouchers", json=payload), 201)
    ok(client.post(f"{base}/vouchers/{voucher['id']}/audit", json={"actor": "审核员"}))
    return ok(client.post(f"{base}/vouchers/{voucher['id']}/post", json={"actor": "记账员"}))


def test_full_small_business_bookkeeping_flow(client) -> None:
    ledger_id = setup_ledger(client)
    base = f"/api/v1/ledgers/{ledger_id}"

    accounts = ok(client.get(base + "/accounts", params={"active_only": "false"}))
    assert len(accounts) == 250
    assert next(a for a in accounts if a["code"] == "5403")["is_leaf"] is False

    customer = ok(
        client.post(
            base + "/aux-items",
            json={"aux_type": "customer", "code": "C001", "name": "测试客户"},
        ),
        201,
    )

    sale_payload = {
        "voucher_date": "2026-01-05",
        "voucher_word": "记",
        "prepared_by": "记账员",
        "lines": [
            {
                "summary": "销售商品",
                "account_code": "1122",
                "aux_item_id": customer["id"],
                "debit_cents": 100_000,
                "credit_cents": 0,
            },
            {
                "summary": "销售商品",
                "account_code": "500101",
                "debit_cents": 0,
                "credit_cents": 100_000,
            },
        ],
    }
    unbalanced = dict(sale_payload)
    unbalanced["lines"] = [dict(sale_payload["lines"][0], debit_cents=99_999), sale_payload["lines"][1]]
    error = client.post(base + "/vouchers", json=unbalanced)
    assert error.status_code == 422
    assert error.json()["error"]["code"] == "VOUCHER_UNBALANCED"

    sale = ok(client.post(base + "/vouchers", json=sale_payload), 201)
    assert sale["status"] == "DRAFT"
    assert sale["voucher_no"] == 1
    direct_post = client.post(f"{base}/vouchers/{sale['id']}/post", json={"actor": "记账员"})
    assert direct_post.status_code == 409
    assert direct_post.json()["error"]["code"] == "VOUCHER_NOT_AUDITED"
    audited = ok(client.post(f"{base}/vouchers/{sale['id']}/audit", json={"actor": "审核员"}))
    assert audited["status"] == "AUDITED"
    locked_edit = client.put(
        f"{base}/vouchers/{sale['id']}",
        json={
            "voucher_date": "2026-01-05",
            "voucher_word": "记",
            "voucher_no": 1,
            "prepared_by": "记账员",
            "lines": sale_payload["lines"],
        },
    )
    assert locked_edit.status_code == 409
    assert locked_edit.json()["error"]["code"] == "VOUCHER_NOT_DRAFT"
    posted_sale = ok(client.post(f"{base}/vouchers/{sale['id']}/post", json={"actor": "记账员"}))
    assert posted_sale["status"] == "POSTED"

    acquisition_payment = create_and_post(
        client,
        base,
        {
            "voucher_date": "2026-01-10",
            "voucher_word": "记",
            "prepared_by": "记账员",
            "lines": [
                {
                    "summary": "收回货款",
                    "account_code": "100201",
                    "debit_cents": 100_000,
                    "credit_cents": 0,
                    "cash_flow_code": "01",
                },
                {
                    "summary": "收回货款",
                    "account_code": "1122",
                    "aux_item_id": customer["id"],
                    "debit_cents": 0,
                    "credit_cents": 100_000,
                },
            ],
        },
    )
    assert acquisition_payment["status"] == "POSTED"
    # Making the only cash-flow line omit its project must be rejected by the cash gate.
    missing_flow = ok(client.get(base + "/cash-flow-items"))
    assert len(missing_flow) == 16
    no_flow = client.post(
        base + "/vouchers",
        json={
            "voucher_date": "2026-01-11",
            "prepared_by": "记账员",
            "lines": [
                {"summary": "收款", "account_code": "100201", "debit_cents": 10, "credit_cents": 0},
                {"summary": "收款", "account_code": "500101", "debit_cents": 0, "credit_cents": 10},
            ],
        },
    )
    assert no_flow.status_code == 422
    assert no_flow.json()["error"]["code"] == "CASH_FLOW_REQUIRED"

    create_and_post(
        client,
        base,
        {
            "voucher_date": "2026-01-20",
            "prepared_by": "记账员",
            "lines": [
                {"summary": "结转销售成本", "account_code": "540101", "debit_cents": 60_000, "credit_cents": 0},
                {"summary": "结转销售成本", "account_code": "140501", "debit_cents": 0, "credit_cents": 60_000},
            ],
        },
    )

    balances = ok(client.get(base + "/books/account-balances", params={"period": "2026-01", "page_size": 500}))
    assert sum(row["closing_debit_cents"] for row in balances["items"]) == sum(
        row["closing_credit_cents"] for row in balances["items"]
    )
    bank_row = next(row for row in balances["items"] if row["account_code"] == "100201")
    assert bank_row["period_debit_cents"] == 100_000
    assert bank_row["closing_debit_cents"] == 600_000

    journal = ok(client.get(base + "/books/journal", params={"period": "2026-01", "page_size": 100}))
    assert journal["total"] == 6
    detail = ok(client.get(base + "/books/detail-ledger", params={"account_code": "1122", "period": "2026-01"}))
    assert detail["closing_balance_cents"] == 0
    assert detail["entries"]["total"] == 2
    aux_balances = ok(client.get(base + "/books/aux-balances", params={"period": "2026-01"}))
    assert aux_balances["items"] == []

    before_carry = ok(client.get(base + "/reports/income-statement", params={"period": "2026-01"}))
    row_by_line = {row["line_no"]: row for row in before_carry["rows"]}
    assert row_by_line["1"]["primary_cents"] == 100_000
    assert row_by_line["2"]["primary_cents"] == 60_000
    assert row_by_line["32"]["primary_cents"] == 40_000
    hidden_check = next(c for c in before_carry["checks"] if c["code"] == "net_profit_matches_current_year_profit" and c["column"] == "primary")
    assert hidden_check["default_visible"] is False
    assert hidden_check["passed"] is False

    balance_sheet = ok(client.get(base + "/reports/balance-sheet", params={"period": "2026-01"}))
    bs_rows = {row["line_no"]: row for row in balance_sheet["rows"]}
    assert bs_rows["1"]["primary_cents"] == 700_000
    assert bs_rows["9"]["primary_cents"] == 0
    assert bs_rows["30"]["primary_cents"] == bs_rows["53"]["primary_cents"]
    assert all(check["passed"] for check in balance_sheet["checks"])

    cash_flow = ok(client.get(base + "/reports/cash-flow-statement", params={"period": "2026-01"}))
    cf_rows = {row["line_no"]: row for row in cash_flow["rows"]}
    assert cf_rows["1"]["primary_cents"] == 100_000
    assert cf_rows["20"]["primary_cents"] == 100_000
    assert cf_rows["22"]["primary_cents"] == 700_000
    assert all(check["passed"] for check in cash_flow["checks"])

    carry = ok(
        client.post(
            base + "/periods/2026-01/carry-forward-profit",
            json={"actor": "记账员", "voucher_date": "2026-01-31"},
        ),
        201,
    )
    ok(client.post(f"{base}/vouchers/{carry['id']}/audit", json={"actor": "审核员"}))
    ok(client.post(f"{base}/vouchers/{carry['id']}/post", json={"actor": "记账员"}))

    after_carry = ok(client.get(base + "/reports/income-statement", params={"period": "2026-01"}))
    assert after_carry["rows"][0]["primary_cents"] == 100_000
    assert after_carry["rows"][31]["primary_cents"] == 40_000
    hidden_after = next(c for c in after_carry["checks"] if c["code"] == "net_profit_matches_current_year_profit" and c["column"] == "primary")
    assert hidden_after["passed"] is True

    closed = ok(client.post(base + "/periods/2026-01/close", json={"actor": "财务主管"}))
    assert closed["is_closed"] is True
    blocked = client.post(
        base + "/vouchers",
        json={
            "voucher_date": "2026-01-31",
            "prepared_by": "记账员",
            "lines": [
                {"summary": "结账后补录", "account_code": "140501", "debit_cents": 1, "credit_cents": 0},
                {"summary": "结账后补录", "account_code": "3001", "debit_cents": 0, "credit_cents": 1},
            ],
        },
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "PERIOD_CLOSED"
    reopened = ok(client.post(base + "/periods/2026-01/reopen", json={"actor": "财务主管"}))
    assert reopened["is_closed"] is False
    ok(client.post(base + "/periods/2026-01/close", json={"actor": "财务主管"}))

    # Red-letter reversal must create a new DRAFT with reversed sides while keeping the original immutable.
    reversal = ok(
        client.post(f"{base}/vouchers/{posted_sale['id']}/reverse", json={"actor": "财务主管", "voucher_date": "2026-02-01", "summary": "红字冲销测试"}),
        201,
    )
    assert reversal["status"] == "DRAFT"
    assert reversal["reversal_of_id"] == posted_sale["id"]
    assert reversal["lines"][0]["credit_cents"] == 100_000
    assert reversal["lines"][1]["debit_cents"] == 100_000

    export = client.get(base + "/reports/income-statement/export", params={"period": "2026-01"})
    assert export.status_code == 200
    assert export.content.startswith(b"PK")
    backup = client.get(base + "/backup")
    assert backup.status_code == 200
    with zipfile.ZipFile(io.BytesIO(backup.content)) as archive:
        assert f"ledger/{ledger_id}.db" in archive.namelist()
    csv_bundle = client.get(base + "/exports/csv", params={"period": "2026-01"})
    assert csv_bundle.status_code == 200
    with zipfile.ZipFile(io.BytesIO(csv_bundle.content)) as archive:
        csv_names = [name for name in archive.namelist() if name.endswith(".csv")]
        assert len(csv_names) == 13
        assert any(name.endswith("凭证分录.csv") for name in csv_names)
        report_csv = archive.read(next(name for name in csv_names if name.endswith("资产负债表.csv")))
        assert report_csv.startswith(b"\xef\xbb\xbf")
        assert "资产总计" in report_csv.decode("utf-8-sig")
    single_csv = client.get(base + "/exports/csv/account_balances", params={"period": "2026-01"})
    assert single_csv.status_code == 200
    assert single_csv.headers["content-type"].startswith("text/csv")
    assert single_csv.content.startswith(b"\xef\xbb\xbf")
    assert "科目余额表" not in single_csv.text  # header starts with account code, not the title
    assert "期初借方(分)" in single_csv.content.decode("utf-8-sig")

    verified = ok(client.post(base + "/verify"))
    assert verified["ok"] is True, verified["issues"]


def test_customer_company_ledger_continuous_totals(client) -> None:
    ledger_id = setup_ledger(client)
    base = f"/api/v1/ledgers/{ledger_id}"
    customer = ok(
        client.post(
            base + "/customer-companies",
            json={"code": "KH001", "name": "宁波远航贸易有限公司", "contact_name": "王经理"},
        ),
        201,
    )
    cid = customer["id"]
    trade = ok(
        client.post(
            f"{base}/customer-companies/{cid}/trades",
            json={
                "trade_date": "2026-01-06",
                "trade_type": "SELL",
                "product_name": "A 产品",
                "quantity": 10,
                "unit_price_cents": 10_000,
                "freight_cents": 2_000,
                "cost_cents": 60_000,
            },
        ),
        201,
    )
    assert trade["total_amount_cents"] == 100_000
    assert trade["profit_cents"] == 38_000
    flow = ok(
        client.post(
            f"{base}/customer-companies/{cid}/cash-flows",
            json={"flow_date": "2026-01-10", "direction": "IN", "amount_cents": 40_000, "trade_id": trade["id"]},
        ),
        201,
    )
    summary = ok(client.get(f"{base}/customer-companies/{cid}/summary", params={"fiscal_year": 2026, "period": "2026-01"}))
    assert summary["lifetime_totals"]["continuous_total_cents"] == 100_000
    assert summary["lifetime_totals"]["total_profit_cents"] == 38_000
    assert summary["lifetime_totals"]["receivable_cents"] == 60_000
    assert summary["lifetime_totals"]["has_debt"] is True
    assert summary["lifetime_totals"]["debt_status"] == "CUSTOMER_OWES"
    assert summary["annual_totals"]["total_sales_cents"] == 100_000
    assert summary["monthly_totals"]["total_trade_cents"] == 100_000
    listing = ok(client.get(base + "/customer-companies"))
    assert listing["items"][0]["lifetime_totals"]["continuous_total_cents"] == 100_000
    bad_buy = client.post(
        f"{base}/customer-companies/{cid}/trades",
        json={
            "trade_date": "2026-01-07",
            "trade_type": "BUY",
            "product_name": "B 产品",
            "quantity": 2,
            "unit_price_cents": 100,
            "cost_cents": 1,
        },
    )
    assert bad_buy.status_code == 422
    assert client.delete(f"{base}/customer-companies/{cid}/cash-flows/{flow['id']}").status_code == 204
    assert client.delete(f"{base}/customer-companies/{cid}/trades/{trade['id']}").status_code == 204
    empty = ok(client.get(f"{base}/customer-companies/{cid}/summary", params={"fiscal_year": 2026, "period": "2026-01"}))
    assert empty["lifetime_totals"]["continuous_total_cents"] == 0
    assert empty["lifetime_totals"]["has_debt"] is False


def test_bank_statement_csv_xlsx_import_and_batch_vouchers(client) -> None:
    ledger_id = setup_ledger(client)
    base = f"/api/v1/ledgers/{ledger_id}"
    csv_data = (
        "tx_date,counterparty,summary,amount\r\n"
        "2026-01-05,甲公司,销售收款,1000.00\r\n"
        "2026-01-06,乙公司,采购付款,-400.50\r\n"
    ).encode("utf-8-sig")
    imported = ok(
        client.post(
            base + "/bank-statements/import",
            data={"account_code": "100201"},
            files={"file": ("bank.csv", csv_data, "text/csv")},
        ),
        201,
    )
    assert imported["total_rows"] == 2
    statements = ok(client.get(base + "/bank-statements"))
    assert statements["total"] == 2
    by_amount = {item["amount_cents"]: item for item in statements["items"]}
    assert by_amount[100_000]["tx_date"] == "2026-01-05"
    assert by_amount[-40_050]["summary"] == "采购付款"
    result = ok(
        client.post(
            base + "/bank-statements/generate-vouchers",
            json={
                "actor": "出纳",
                "items": [
                    {"statement_id": by_amount[100_000]["id"], "counter_account_code": "500101", "cash_flow_code": "01"},
                    {"statement_id": by_amount[-40_050]["id"], "counter_account_code": "140301", "cash_flow_code": "03"},
                ],
            },
        ),
        201,
    )
    assert len(result["vouchers"]) == 2
    inflow, outflow = result["vouchers"]
    assert inflow["status"] == "DRAFT"
    assert inflow["lines"][0]["account_code"] == "100201" and inflow["lines"][0]["debit_cents"] == 100_000
    assert inflow["lines"][1]["account_code"] == "500101" and inflow["lines"][1]["credit_cents"] == 100_000
    assert outflow["lines"][0]["account_code"] == "140301" and outflow["lines"][0]["debit_cents"] == 40_050
    assert outflow["lines"][1]["account_code"] == "100201" and outflow["lines"][1]["credit_cents"] == 40_050
    linked = ok(client.get(base + "/bank-statements", params={"linked": "linked"}))
    assert linked["total"] == 2
    retry = client.post(
        base + "/bank-statements/generate-vouchers",
        json={"actor": "出纳", "items": [{"statement_id": by_amount[100_000]["id"], "counter_account_code": "500101", "cash_flow_code": "01"}]},
    )
    assert retry.status_code == 409
    assert retry.json()["error"]["code"] == "BANK_STATEMENT_ALREADY_LINKED"

    # Invalid rows roll back the whole import.
    bad = "tx_date,counterparty,summary,amount\r\n2026-01-09,丙公司,错误金额,12.345\r\n".encode("utf-8")
    invalid = client.post(
        base + "/bank-statements/import",
        data={"account_code": "100201"},
        files={"file": ("bad.csv", bad, "text/csv")},
    )
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "BANK_IMPORT_INVALID"
    assert ok(client.get(base + "/bank-statements"))["total"] == 2

    # XLSX import uses the same headers and Decimal parsing.
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["tx_date", "counterparty", "summary", "amount"])
    sheet.append(["2026-02-01", "丙公司", "Excel 导入收款", "200.00"])
    stream = io.BytesIO()
    workbook.save(stream)
    xlsx_result = ok(
        client.post(
            base + "/bank-statements/import",
            data={"account_code": "100201"},
            files={"file": ("bank.xlsx", stream.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        ),
        201,
    )
    assert xlsx_result["total_rows"] == 1
    assert ok(client.get(base + "/bank-statements"))["total"] == 3


def test_excel_account_and_voucher_import_export(client) -> None:
    from openpyxl import load_workbook

    source_id = setup_ledger(client)
    source = f"/api/v1/ledgers/{source_id}"
    create_and_post(
        client,
        source,
        {
            "voucher_date": "2026-01-15",
            "prepared_by": "测试员",
            "lines": [
                {"summary": "Excel 导出测试", "account_code": "140501", "debit_cents": 12_345, "credit_cents": 0},
                {"summary": "Excel 导出测试", "account_code": "3001", "debit_cents": 0, "credit_cents": 12_345},
            ],
        },
    )
    voucher_xlsx = client.get(source + "/vouchers/export", params={"period": "2026-01"})
    assert voucher_xlsx.status_code == 200
    workbook = load_workbook(io.BytesIO(voucher_xlsx.content), read_only=True)
    headers = [cell.value for cell in next(workbook.active.iter_rows())]
    workbook.close()
    assert headers[:4] == ["凭证日期", "凭证字", "凭证号", "制单人"]

    account_xlsx = client.get(source + "/accounts/export")
    assert account_xlsx.status_code == 200
    workbook = load_workbook(io.BytesIO(account_xlsx.content))
    sheet = workbook.active
    sheet.append(["9901", "测试导入科目", "", "资产", "借", "客户", "启用"])
    stream = io.BytesIO()
    workbook.save(stream)

    target_ledger = ok(client.post("/api/v1/ledgers", json={"name": "Excel 导入测试账套"}), 201)
    target = f"/api/v1/ledgers/{target_ledger['id']}"
    summary = ok(client.post(target + "/accounts/import", files={"file": ("accounts.xlsx", stream.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}))
    assert summary["created"] == 1
    imported_account = ok(client.get(target + "/accounts/9901"))
    assert imported_account["aux_types"] == ["customer"]
    voucher_import = ok(
        client.post(target + "/vouchers/import", files={"file": ("vouchers.xlsx", voucher_xlsx.content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}),
        201,
    )
    assert voucher_import["created"] == 1
    vouchers = ok(client.get(target + "/vouchers", params={"period": "2026-01"}))
    assert vouchers["total"] == 1
    assert vouchers["items"][0]["status"] == "DRAFT"
    assert vouchers["items"][0]["debit_total_cents"] == 12_345


def test_backup_restore_creates_new_ledger_with_attachments(client) -> None:
    ledger_id = setup_ledger(client)
    base = f"/api/v1/ledgers/{ledger_id}"
    draft = ok(
        client.post(
            base + "/vouchers",
            json={
                "voucher_date": "2026-01-18",
                "prepared_by": "测试员",
                "lines": [
                    {"summary": "待补附件", "account_code": "140501", "debit_cents": 500, "credit_cents": 0},
                    {"summary": "待补附件", "account_code": "3001", "debit_cents": 0, "credit_cents": 500},
                ],
            },
        ),
        201,
    )
    attachment = ok(
        client.post(f"{base}/vouchers/{draft['id']}/attachments", files={"file": ("凭证附件.png", b"\x89PNG\r\n\x1a\nfake", "image/png")}),
        201,
    )
    assert attachment["items"][0]["name"] == "凭证附件.png"
    backup = client.get(base + "/backup")
    assert backup.status_code == 200
    restored = ok(
        client.post("/api/v1/ledgers/restore", files={"file": ("backup.zip", backup.content, "application/zip")}),
        201,
    )
    assert restored["id"] != ledger_id
    assert restored["name"].startswith("恢复账套-")
    ledgers = ok(client.get("/api/v1/ledgers"))
    assert {item["id"] for item in ledgers} >= {ledger_id, restored["id"]}
    restored_base = f"/api/v1/ledgers/{restored['id']}"
    assert ok(client.get(restored_base + "/accounts", params={"active_only": "false"})).__len__() == 250
    restored_attachments = ok(client.get(f"{restored_base}/vouchers/{draft['id']}/attachments"))
    assert restored_attachments["items"][0]["name"] == "凭证附件.png"
    downloaded = client.get(f"{restored_base}/vouchers/{draft['id']}/attachments/{'凭证附件.png'}")
    assert downloaded.status_code == 200
    assert downloaded.content.startswith(b"\x89PNG")
    # The original ledger remains untouched.
    assert ok(client.get(base + "/accounts", params={"active_only": "false"})).__len__() == 250
    bad_restore = client.post("/api/v1/ledgers/restore", files={"file": ("bad.zip", b"not-a-zip", "application/zip")})
    assert bad_restore.status_code == 422
    assert bad_restore.json()["error"]["code"] == "BACKUP_INVALID"


def test_voucher_template_crud(client) -> None:
    ledger_id = setup_ledger(client)
    base = f"/api/v1/ledgers/{ledger_id}"
    template = ok(
        client.post(
            base + "/voucher-templates",
            json={
                "name": "每月计提折旧",
                "description": "常用模板",
                "lines": [
                    {"summary": "计提折旧", "account_code": "560205", "debit_cents": 10_000, "credit_cents": 0},
                    {"summary": "计提折旧", "account_code": "160205", "debit_cents": 0, "credit_cents": 10_000},
                ],
            },
        ),
        201,
    )
    assert template["name"] == "每月计提折旧"
    templates = ok(client.get(base + "/voucher-templates"))
    assert len(templates) == 1
    updated = ok(
        client.put(
            f"{base}/voucher-templates/{template['id']}",
            json={
                "name": "每月计提折旧（新）",
                "description": "更新说明",
                "is_active": True,
                "lines": [
                    {key: line[key] for key in ("summary", "account_code", "aux_item_id", "debit_cents", "credit_cents", "cash_flow_code")}
                    for line in template["lines"]
                ],
            },
        )
    )
    assert updated["name"] == "每月计提折旧（新）"
    assert client.delete(f"{base}/voucher-templates/{template['id']}").status_code == 204
    assert ok(client.get(base + "/voucher-templates")) == []
