from __future__ import annotations

import uuid

import httpx
import pytest


@pytest.mark.e2e
def test_inventory_and_debt_follow_trade_changes(client: httpx.Client) -> None:
    def post(path, **payload):
        return client.post(path, json=payload).raise_for_status().json()

    def get(path, **params):
        return client.get(path, params=params).raise_for_status().json()

    ledger = post("/api/v1/ledgers", name=f"库存验收-{uuid.uuid4().hex[:8]}")
    base = f"/api/v1/ledgers/{ledger['id']}"
    seller = post(f"{base}/customer-companies", code="A01", name="甲公司")
    buyer = post(f"{base}/customer-companies", code="B01", name="乙公司")
    supplier = f"{base}/customer-companies/{seller['id']}"
    customer = f"{base}/customer-companies/{buyer['id']}"
    assert get(f"{base}/inventory")["items"] == []
    assert get(f"{base}/customer-debt-overview") == {
        "receivable_cents": 0, "payable_cents": 0,
        "received_excess_cents": 0, "paid_excess_cents": 0,
    }

    def set_opening(quantity):
        return client.put(f"{base}/inventory/opening", json={
            "product_name": "电缆", "unit": "卷", "quantity": quantity,
        })

    assert set_opening(-1).status_code == 422
    assert set_opening(4).status_code == 204
    assert set_opening(5).status_code == 204
    assert get(f"{base}/field-suggestions/product_name", q="电") == ["电缆"]
    post(f"{supplier}/trades", trade_date="2025-12-31", trade_type="BUY", product_name="电缆",
         unit="卷", quantity=12, unit_price_cents=100, note="老批次")
    sale = post(f"{customer}/trades", trade_date="2026-01-05", trade_type="SELL", product_name="电缆",
                unit="卷", quantity=4, unit_price_cents=500, note="配送")
    other_sale = post(f"{customer}/trades", trade_date="2026-01-02", trade_type="SELL",
                      product_name="电缆", unit="箱", quantity=1, unit_price_cents=200)
    post(f"{customer}/cash-flows", flow_date="2026-01-05", direction="IN",
         amount_cents=700, flow_type="PAYMENT")
    post(f"{supplier}/cash-flows", flow_date="2026-01-05", direction="IN",
         amount_cents=100, flow_type="PAYMENT")

    def quantities(path=base):
        return {(row["product_name"], row["unit"]): row["stock_quantity"]
                for row in get(f"{path}/inventory")["items"]}

    assert quantities() == {("电缆", "卷"): 13, ("电缆", "箱"): -1}
    assert get(f"{base}/customer-debt-overview") == {
        "receivable_cents": 1500, "payable_cents": 1200,
        "received_excess_cents": 100, "paid_excess_cents": 0,
    }
    second = get(f"{customer}/trades", q="电", page=2, page_size=1)
    assert second["total"] == 2
    assert second["items"][0]["id"] == other_sale["id"]
    filtered = get(f"{customer}/trades", q="配送", trade_type="SELL",
                   date_from="2026-01-05", date_to="2026-01-05")
    assert [row["id"] for row in filtered["items"]] == [sale["id"]]
    assert get(f"{customer}/trades", q="%", trade_type="SELL")["total"] == 0
    assert get(f"{supplier}/trades", q="老批次")["total"] == 1

    sale_path = f"{customer}/trades/{sale['id']}"
    saved = client.patch(sale_path, json={"trade_type": "BUY", "product_name": "网线",
                                         "quantity": 3, "trade_date": "2025-12-30"})
    assert saved.raise_for_status().json()["total_amount_cents"] == 1500
    assert quantities() == {("电缆", "卷"): 17, ("电缆", "箱"): -1, ("网线", "卷"): 3}
    assert get(f"{base}/customer-debt-overview") == {
        "receivable_cents": 0, "payable_cents": 2700,
        "received_excess_cents": 600, "paid_excess_cents": 0,
    }
    assert client.delete(sale_path).status_code == 204
    assert quantities() == {("电缆", "卷"): 17, ("电缆", "箱"): -1}
    assert get(f"{base}/customer-debt-overview")["payable_cents"] == 1200

    backup = client.get(f"{base}/backup").raise_for_status().content
    restored = client.post("/api/v1/ledgers/restore", files={
        "file": ("backup.zip", backup, "application/zip"),
    }).raise_for_status().json()
    restored_path = f"/api/v1/ledgers/{restored['id']}"
    assert quantities(restored_path) == quantities()
    assert get(f"{restored_path}/customer-debt-overview") == get(f"{base}/customer-debt-overview")
