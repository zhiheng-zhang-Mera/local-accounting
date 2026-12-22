from __future__ import annotations

from pathlib import Path

import yaml
from openapi_spec_validator import validate

REQUIRED_OPERATION_IDS = {
    "getHealth",
    "listLedgers",
    "createLedger",
    "listAccounts",
    "replaceOpeningBalances",
    "closePeriod",
    "reopenPeriod",
    "carryForwardProfit",
    "listVouchers",
    "createVoucher",
    "updateVoucher",
    "deleteVoucher",
    "auditVoucher",
    "unauditVoucher",
    "postVoucher",
    "reverseVoucher",
    "uploadAttachment",
    "createVoucherTemplate",
    "getBalanceSheet",
    "getIncomeStatement",
    "getCashFlowStatement",
    "exportReport",
    "getAccountBalances",
    "getGeneralLedger",
    "getDetailLedger",
    "getJournal",
    "getAuxBalances",
    "getAuxDetail",
    "importBankStatements",
    "generateVouchersFromBankStatements",
    "exportBackup",
    "restoreLedger",
    "exportAccounts",
    "importAccounts",
    "exportVouchers",
    "importVouchers",
    "listAuditLogs",
    "verifyLedger",
    "exportCsvBundle",
    "exportCsvDataset",
    "getOpeningBalances",
    "getMonthlyOpeningRecord",
    "rebuildMonthlyOpeningRecord",
    "listCustomerCompanies",
    "createCustomerCompany",
    "getCustomerCompanySummary",
    "createCustomerTrade",
    "updateCustomerTrade",
    "deleteCustomerTrade",
    "createCustomerCashFlow",
    "updateCustomerCashFlow",
    "deleteCustomerCashFlow",
}


def load_contract(repo: Path) -> dict:
    return yaml.safe_load((repo / "contracts" / "openapi.yaml").read_text(encoding="utf-8"))


def test_openapi_is_valid_and_operation_ids_are_unique(repo: Path) -> None:
    document = load_contract(repo)
    validate(document)
    assert document["openapi"] == "3.0.3"
    assert document["info"]["version"] == "1.1.0"
    assert document["servers"][0]["url"] == "http://127.0.0.1:8000"
    operation_ids = [
        operation["operationId"]
        for path_item in document["paths"].values()
        for method, operation in path_item.items()
        if method in {"get", "post", "put", "patch", "delete"}
    ]
    assert len(operation_ids) == len(set(operation_ids)) == 76
    assert len(document["paths"]) == 56
    assert all(path.startswith("/api/v1/") for path in document["paths"])
    assert REQUIRED_OPERATION_IDS <= set(operation_ids)


def test_all_money_fields_are_integer_cents_and_no_float_schemas(repo: Path) -> None:
    document = load_contract(repo)

    def walk(node):
        if isinstance(node, dict):
            yield node
            for value in node.values():
                yield from walk(value)
        elif isinstance(node, list):
            for value in node:
                yield from walk(value)

    for node in walk(document):
        assert node.get("type") != "number"
        assert node.get("format") not in {"float", "double"}
        if node.get("type") == "integer":
            assert node.get("format") == "int64" or "enum" in node or node.get("minimum") in {0, 1, 500, 65535}

    schemas = document["components"]["schemas"]
    for schema_name in (
        "VoucherLineInput",
        "VoucherLine",
        "VoucherSummary",
        "Voucher",
        "OpeningBalance",
        "ReportRow",
        "AccountBalanceRow",
        "BankStatement",
        "CustomerTrade",
        "CustomerCashFlow",
        "CustomerCompanyTotals",
    ):
        props = schemas[schema_name]["properties"]
        for field, schema in props.items():
            if field.endswith("_cents"):
                actual = schema
                if actual.get("type") is None and "allOf" in actual:
                    actual = actual["allOf"][0]
                assert actual.get("type") == "integer", (schema_name, field)
                assert actual.get("format") == "int64", (schema_name, field)


def test_contract_freezes_state_machine_and_cash_flow_gate(repo: Path) -> None:
    document = load_contract(repo)
    voucher_schemas = document["components"]["schemas"]
    assert voucher_schemas["VoucherStatus"]["enum"] == ["DRAFT", "AUDITED", "POSTED"]
    assert voucher_schemas["VoucherCreate"]["properties"]["lines"]["minItems"] == 2
    assert voucher_schemas["VoucherCreate"]["properties"]["voucher_word"]["default"] == "记"
    post = document["paths"]["/api/v1/ledgers/{ledger_id}/vouchers/{voucher_id}/post"]["post"]
    assert "仅 AUDITED 允许过账" in post["description"]
    assert "POSTED 后不可修改、删除或反审核" in post["description"]
    create = document["paths"]["/api/v1/ledgers/{ledger_id}/vouchers"]["post"]
    assert "CASH_FLOW_REQUIRED" in create["description"]
    assert "单" in create["description"] and "事务" in create["description"]
    close = document["paths"]["/api/v1/ledgers/{ledger_id}/periods/{period}/close"]["post"]
    assert "该期及之前所有期间" in close["description"]
    bank_import = document["paths"][
        "/api/v1/ledgers/{ledger_id}/bank-statements/import"
    ]["post"]["requestBody"]["content"]["multipart/form-data"]["schema"]
    assert set(bank_import["required"]) == {"file", "account_code"}
    assert voucher_schemas["ReportCheck"]["properties"]["default_visible"]["type"] == "boolean"
    trade = voucher_schemas["CustomerTradeCreate"]
    assert trade["properties"]["quantity"]["type"] == "integer"
    assert "服务端计算" in trade["description"]
    summary_view = voucher_schemas["CustomerCompanySummaryView"]["properties"]
    assert set(summary_view) == {
        "company",
        "lifetime_totals",
        "annual_totals",
        "monthly_totals",
        "as_of_period",
    }
    monthly = document["paths"][
        "/api/v1/ledgers/{ledger_id}/opening-balances/monthly/rebuild"
    ]["post"]
    assert "monthly_opening_records" in monthly["description"]
