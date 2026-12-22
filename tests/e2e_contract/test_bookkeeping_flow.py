from __future__ import annotations

import uuid

import httpx
import pytest


def _ok(response: httpx.Response, status: int = 200):
    assert response.status_code == status, response.text
    return response.json()


@pytest.mark.e2e
def test_minimal_bookkeeping_flow_through_real_http(client: httpx.Client) -> None:
    """Create an isolated ledger and prove receipts -> reports through black-box HTTP."""
    ledger = _ok(
        client.post(
            "/api/v1/ledgers",
            json={
                "name": f"契约验收账套-{uuid.uuid4().hex[:8]}",
                "company_name": "衡账契约验收小微企业",
            },
        ),
        201,
    )
    base = f"/api/v1/ledgers/{ledger['id']}"

    accounts = _ok(client.get(base + "/accounts", params={"active_only": "true"}))
    assert len([item for item in accounts if item["is_leaf"]]) == 211
    all_accounts = _ok(client.get(base + "/accounts", params={"active_only": "false"}))
    assert len([item for item in all_accounts if item["is_leaf"]]) == 212

    voucher = _ok(
        client.post(
            base + "/vouchers",
            json={
                "voucher_date": "2026-01-08",
                "voucher_word": "记",
                "prepared_by": "契约测试",
                "lines": [
                    {
                        "summary": "现销商品",
                        "account_code": "1001",
                        "debit_cents": 100_000,
                        "credit_cents": 0,
                        "cash_flow_code": "01",
                    },
                    {
                        "summary": "现销商品",
                        "account_code": "500101",
                        "debit_cents": 0,
                        "credit_cents": 100_000,
                    },
                ],
            },
        ),
        201,
    )
    assert voucher["status"] == "DRAFT"
    _ok(client.post(f"{base}/vouchers/{voucher['id']}/audit", json={"actor": "审核员"}))
    _ok(client.post(f"{base}/vouchers/{voucher['id']}/post", json={"actor": "记账员"}))

    cash_flow = _ok(client.get(base + "/reports/cash-flow-statement", params={"period": "2026-01"}))
    rows = {row["line_no"]: row for row in cash_flow["rows"]}
    assert rows["1"]["primary_cents"] == 100_000
    assert rows["20"]["primary_cents"] == 100_000
    assert rows["22"]["primary_cents"] == 100_000
    assert all(check["passed"] for check in cash_flow["checks"])

    balance = _ok(client.get(base + "/reports/balance-sheet", params={"period": "2026-01"}))
    bs_rows = {row["line_no"]: row for row in balance["rows"]}
    assert bs_rows["1"]["primary_cents"] == 100_000
    assert bs_rows["30"]["primary_cents"] == bs_rows["53"]["primary_cents"] == 100_000
    assert all(check["passed"] for check in balance["checks"])

    income = _ok(client.get(base + "/reports/income-statement", params={"period": "2026-01"}))
    income_rows = {row["line_no"]: row for row in income["rows"]}
    assert income_rows["1"]["primary_cents"] == 100_000
    assert income_rows["32"]["primary_cents"] == 100_000

    verified = _ok(client.post(base + "/verify"))
    assert verified["ok"] is True, verified["issues"]
