from __future__ import annotations

from typing import Any

from app.db.connection import transaction
from app.domain.accounting_engine.engine import (
    AccountingError,
    debt_status,
    validate_date_and_period,
    validate_period,
)
from app.services.accounting import get_aux_item, insert_audit, one, rows
from app.services.ledger_manager import utc_now


CUSTOMER_SELECT = """
    SELECT a.id, a.code, a.name, a.is_active, c.contact_name, c.phone, c.remark,
           c.created_at, c.updated_at, t.continuous_total_cents, t.total_sales_cents,
           t.total_purchases_cents, t.total_freight_cents, t.total_cost_cents,
           t.total_profit_cents, t.total_cash_in_cents, t.total_cash_out_cents,
           t.receivable_cents, t.payable_cents
    FROM aux_items a
    JOIN customer_companies c ON c.aux_item_id = a.id
    JOIN customer_company_totals t ON t.customer_id = a.id
    WHERE a.aux_type = 'customer'
"""


def _company(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "contact_name": row["contact_name"],
        "phone": row["phone"],
        "remark": row["remark"],
        "is_active": bool(row["is_active"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _totals(row: dict[str, Any]) -> dict[str, Any]:
    receivable = int(row["receivable_cents"])
    payable = int(row["payable_cents"])
    has_debt, status = debt_status(receivable, payable)
    return {
        "continuous_total_cents": int(row["continuous_total_cents"]),
        "total_sales_cents": int(row["total_sales_cents"]),
        "total_purchases_cents": int(row["total_purchases_cents"]),
        "total_freight_cents": int(row["total_freight_cents"]),
        "total_cost_cents": int(row["total_cost_cents"]),
        "total_profit_cents": int(row["total_profit_cents"]),
        "total_cash_in_cents": int(row["total_cash_in_cents"]),
        "total_cash_out_cents": int(row["total_cash_out_cents"]),
        "receivable_cents": receivable,
        "payable_cents": payable,
        "has_debt": has_debt,
        "debt_status": status,
    }


def _customer_row(conn, customer_id: int) -> dict[str, Any]:
    row = one(conn, CUSTOMER_SELECT + " AND a.id = ?", (customer_id,))
    if row is None:
        raise AccountingError("CUSTOMER_NOT_FOUND", f"客户公司 {customer_id} 不存在", status_code=404)
    return row


def list_customer_companies(
    conn,
    *,
    keyword: str | None = None,
    active_only: bool = True,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    where = "1=1"
    params: list[Any] = []
    if keyword:
        where += " AND (a.code LIKE ? OR a.name LIKE ? OR c.contact_name LIKE ?)"
        like = f"%{keyword}%"
        params.extend([like, like, like])
    if active_only:
        where += " AND a.is_active = 1"
    total = int(one(conn, f"SELECT COUNT(*) AS c FROM aux_items a JOIN customer_companies c ON c.aux_item_id=a.id WHERE a.aux_type='customer' AND {where}", tuple(params))["c"])
    offset = (page - 1) * page_size
    data = rows(conn, CUSTOMER_SELECT + f" AND {where} ORDER BY a.code, a.id LIMIT ? OFFSET ?", tuple(params + [page_size, offset]))
    items = []
    for row in data:
        item = _company(row)
        item["lifetime_totals"] = _totals(row)
        items.append(item)
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def get_customer_company(conn, customer_id: int) -> dict[str, Any]:
    return _company(_customer_row(conn, customer_id))


def create_customer_company(conn, payload: dict[str, Any]) -> dict[str, Any]:
    if one(conn, "SELECT 1 FROM aux_items WHERE aux_type = 'customer' AND code = ?", (payload["code"],)):
        raise AccountingError("CUSTOMER_CODE_EXISTS", f"客户公司编码 {payload['code']} 已存在", status_code=409)
    now = utc_now()
    with transaction(conn):
        cur = conn.execute(
            "INSERT INTO aux_items(aux_type, code, name, is_active, created_at) VALUES ('customer', ?, ?, ?, ?)",
            (payload["code"], payload["name"], int(payload.get("is_active", True)), now),
        )
        customer_id = int(cur.lastrowid)
        conn.execute(
            "UPDATE customer_companies SET contact_name = ?, phone = ?, remark = ?, updated_at = ? WHERE aux_item_id = ?",
            (
                payload.get("contact_name", ""),
                payload.get("phone", ""),
                payload.get("remark", ""),
                now,
                customer_id,
            ),
        )
        insert_audit(conn, "CUSTOMER_CREATE", "customer_company", customer_id, None, "system", {"code": payload["code"]})
    return get_customer_company(conn, customer_id)


def update_customer_company(conn, customer_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    current = _customer_row(conn, customer_id)
    changes = {key: value for key, value in payload.items() if value is not None}
    now = utc_now()
    with transaction(conn):
        conn.execute(
            "UPDATE aux_items SET name = ?, is_active = ? WHERE id = ?",
            (changes.get("name", current["name"]), int(changes.get("is_active", bool(current["is_active"]))), customer_id),
        )
        conn.execute(
            "UPDATE customer_companies SET contact_name = ?, phone = ?, remark = ?, updated_at = ? WHERE aux_item_id = ?",
            (
                changes.get("contact_name", current["contact_name"]),
                changes.get("phone", current["phone"]),
                changes.get("remark", current["remark"]),
                now,
                customer_id,
            ),
        )
        insert_audit(conn, "CUSTOMER_UPDATE", "customer_company", customer_id, None, "system", changes)
    return get_customer_company(conn, customer_id)


def _period_totals(conn, customer_id: int, fiscal_year: int | None, period: str | None) -> dict[str, Any]:
    trade_where = "customer_id = ?"
    trade_params: list[Any] = [customer_id]
    cash_where = "customer_id = ?"
    cash_params: list[Any] = [customer_id]
    scope = "LIFETIME"
    if fiscal_year is not None:
        scope = "ANNUAL"
        trade_where += " AND fiscal_year = ?"
        trade_params.append(fiscal_year)
        cash_where += " AND fiscal_year = ?"
        cash_params.append(fiscal_year)
    if period is not None:
        scope = "MONTHLY"
        trade_where += " AND period = ?"
        trade_params.append(period)
        cash_where += " AND period = ?"
        cash_params.append(period)
    trade = one(
        conn,
        f"""
        SELECT COALESCE(SUM(CASE WHEN trade_type='SELL' THEN total_amount_cents ELSE 0 END), 0) AS sales,
               COALESCE(SUM(CASE WHEN trade_type='BUY' THEN total_amount_cents ELSE 0 END), 0) AS purchases,
               COALESCE(SUM(freight_cents), 0) AS freight,
               COALESCE(SUM(CASE WHEN trade_type='SELL' THEN cost_cents ELSE 0 END), 0) AS cost,
               COALESCE(SUM(profit_cents), 0) AS profit
        FROM customer_trades WHERE {trade_where}
        """,
        tuple(trade_params),
    )
    cash = one(
        conn,
        f"""
        SELECT COALESCE(SUM(CASE WHEN direction='IN' THEN amount_cents ELSE 0 END), 0) AS cash_in,
               COALESCE(SUM(CASE WHEN direction='OUT' THEN amount_cents ELSE 0 END), 0) AS cash_out
        FROM customer_cash_flows WHERE {cash_where}
        """,
        tuple(cash_params),
    )
    sales = int(trade["sales"])
    purchases = int(trade["purchases"])
    return {
        "scope": scope,
        "fiscal_year": fiscal_year if scope == "ANNUAL" else (int(period[:4]) if period else fiscal_year),
        "period": period if scope == "MONTHLY" else None,
        "total_trade_cents": sales + purchases,
        "total_sales_cents": sales,
        "total_purchases_cents": purchases,
        "total_freight_cents": int(trade["freight"]),
        "total_cost_cents": int(trade["cost"]),
        "total_profit_cents": int(trade["profit"]),
        "total_cash_in_cents": int(cash["cash_in"]),
        "total_cash_out_cents": int(cash["cash_out"]),
    }


def get_customer_summary(conn, customer_id: int, fiscal_year: int, period: str) -> dict[str, Any]:
    validate_period(period)
    if int(period[:4]) != fiscal_year:
        raise AccountingError("INVALID_PERIOD", "period 的年份必须与 fiscal_year 一致")
    row = _customer_row(conn, customer_id)
    return {
        "company": _company(row),
        "lifetime_totals": _totals(row),
        "annual_totals": _period_totals(conn, customer_id, fiscal_year, None),
        "monthly_totals": _period_totals(conn, customer_id, fiscal_year, period),
        "as_of_period": period,
    }


def _trade_response(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "customer_id": row["customer_id"],
        "fiscal_year": row["fiscal_year"],
        "period": row["period"],
        "trade_date": row["trade_date"],
        "trade_type": row["trade_type"],
        "product_code": row["product_code"],
        "product_name": row["product_name"],
        "unit": row["unit"],
        "quantity": row["quantity"],
        "unit_price_cents": row["unit_price_cents"],
        "total_amount_cents": row["total_amount_cents"],
        "freight_cents": row["freight_cents"],
        "cost_cents": row["cost_cents"],
        "profit_cents": row["profit_cents"],
        "note": row["note"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _computed_trade(values: dict[str, Any]) -> dict[str, Any]:
    date_value, period = validate_date_and_period(values["trade_date"])
    trade_type = values["trade_type"]
    quantity = int(values["quantity"])
    price = int(values["unit_price_cents"])
    freight = int(values.get("freight_cents", 0))
    cost = int(values.get("cost_cents", 0))
    if trade_type == "BUY" and cost != 0:
        raise AccountingError("CUSTOMER_TRADE_INVALID", "买入交易的销售成本必须为 0")
    total = quantity * price
    profit = total - cost - freight if trade_type == "SELL" else 0
    return {
        "fiscal_year": int(date_value[:4]),
        "period": period,
        "trade_date": date_value,
        "trade_type": trade_type,
        "product_code": values.get("product_code", ""),
        "product_name": values["product_name"],
        "unit": values.get("unit", ""),
        "quantity": quantity,
        "unit_price_cents": price,
        "total_amount_cents": total,
        "freight_cents": freight,
        "cost_cents": cost,
        "profit_cents": profit,
        "note": values.get("note", ""),
    }


def list_customer_trades(
    conn,
    customer_id: int,
    *,
    fiscal_year: int | None = None,
    period: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    _customer_row(conn, customer_id)
    where = "customer_id = ?"
    params: list[Any] = [customer_id]
    if fiscal_year is not None:
        where += " AND fiscal_year = ?"
        params.append(fiscal_year)
    if period is not None:
        validate_period(period)
        where += " AND period = ?"
        params.append(period)
    total = int(one(conn, f"SELECT COUNT(*) AS c FROM customer_trades WHERE {where}", tuple(params))["c"])
    offset = (page - 1) * page_size
    data = rows(conn, f"SELECT * FROM customer_trades WHERE {where} ORDER BY trade_date DESC, id DESC LIMIT ? OFFSET ?", tuple(params + [page_size, offset]))
    return {"items": [_trade_response(row) for row in data], "total": total, "page": page, "page_size": page_size}


def _get_trade(conn, customer_id: int, trade_id: int) -> dict[str, Any]:
    row = one(conn, "SELECT * FROM customer_trades WHERE id = ? AND customer_id = ?", (trade_id, customer_id))
    if row is None:
        raise AccountingError("CUSTOMER_TRADE_NOT_FOUND", f"客户交易 {trade_id} 不存在", status_code=404)
    return row


def create_customer_trade(conn, customer_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    _customer_row(conn, customer_id)
    values = _computed_trade(payload)
    now = utc_now()
    with transaction(conn):
        cur = conn.execute(
            """
            INSERT INTO customer_trades
              (customer_id, fiscal_year, period, trade_date, trade_type, product_code, product_name, unit,
               quantity, unit_price_cents, total_amount_cents, freight_cents, cost_cents, profit_cents,
               note, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                customer_id,
                values["fiscal_year"],
                values["period"],
                values["trade_date"],
                values["trade_type"],
                values["product_code"],
                values["product_name"],
                values["unit"],
                values["quantity"],
                values["unit_price_cents"],
                values["total_amount_cents"],
                values["freight_cents"],
                values["cost_cents"],
                values["profit_cents"],
                values["note"],
                now,
                now,
            ),
        )
        trade_id = int(cur.lastrowid)
        insert_audit(conn, "CUSTOMER_TRADE_CREATE", "customer_trade", trade_id, values["period"], "system")
    return _trade_response(_get_trade(conn, customer_id, trade_id))


def update_customer_trade(conn, customer_id: int, trade_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    current = _get_trade(conn, customer_id, trade_id)
    merged = {key: current[key] for key in (
        "trade_date", "trade_type", "product_code", "product_name", "unit", "quantity",
        "unit_price_cents", "freight_cents", "cost_cents", "note",
    )}
    merged.update({key: value for key, value in payload.items() if value is not None})
    values = _computed_trade(merged)
    now = utc_now()
    with transaction(conn):
        conn.execute(
            """
            UPDATE customer_trades SET fiscal_year=?, period=?, trade_date=?, trade_type=?, product_code=?,
              product_name=?, unit=?, quantity=?, unit_price_cents=?, total_amount_cents=?, freight_cents=?,
              cost_cents=?, profit_cents=?, note=?, updated_at=? WHERE id=? AND customer_id=?
            """,
            (
                values["fiscal_year"],
                values["period"],
                values["trade_date"],
                values["trade_type"],
                values["product_code"],
                values["product_name"],
                values["unit"],
                values["quantity"],
                values["unit_price_cents"],
                values["total_amount_cents"],
                values["freight_cents"],
                values["cost_cents"],
                values["profit_cents"],
                values["note"],
                now,
                trade_id,
                customer_id,
            ),
        )
        insert_audit(conn, "CUSTOMER_TRADE_UPDATE", "customer_trade", trade_id, values["period"], "system")
    return _trade_response(_get_trade(conn, customer_id, trade_id))


def delete_customer_trade(conn, customer_id: int, trade_id: int) -> None:
    current = _get_trade(conn, customer_id, trade_id)
    with transaction(conn):
        conn.execute("DELETE FROM customer_trades WHERE id = ? AND customer_id = ?", (trade_id, customer_id))
        insert_audit(conn, "CUSTOMER_TRADE_DELETE", "customer_trade", trade_id, current["period"], "system")


def _cash_flow_response(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "customer_id": row["customer_id"],
        "trade_id": row["trade_id"],
        "fiscal_year": row["fiscal_year"],
        "period": row["period"],
        "flow_date": row["flow_date"],
        "direction": row["direction"],
        "amount_cents": row["amount_cents"],
        "flow_type": row["flow_type"],
        "note": row["note"],
        "created_at": row["created_at"],
    }


def list_customer_cash_flows(
    conn,
    customer_id: int,
    *,
    fiscal_year: int | None = None,
    period: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    _customer_row(conn, customer_id)
    where = "customer_id = ?"
    params: list[Any] = [customer_id]
    if fiscal_year is not None:
        where += " AND fiscal_year = ?"
        params.append(fiscal_year)
    if period is not None:
        validate_period(period)
        where += " AND period = ?"
        params.append(period)
    total = int(one(conn, f"SELECT COUNT(*) AS c FROM customer_cash_flows WHERE {where}", tuple(params))["c"])
    offset = (page - 1) * page_size
    data = rows(conn, f"SELECT * FROM customer_cash_flows WHERE {where} ORDER BY flow_date DESC, id DESC LIMIT ? OFFSET ?", tuple(params + [page_size, offset]))
    return {"items": [_cash_flow_response(row) for row in data], "total": total, "page": page, "page_size": page_size}


def _get_cash_flow(conn, customer_id: int, flow_id: int) -> dict[str, Any]:
    row = one(conn, "SELECT * FROM customer_cash_flows WHERE id = ? AND customer_id = ?", (flow_id, customer_id))
    if row is None:
        raise AccountingError("CUSTOMER_CASH_FLOW_NOT_FOUND", f"资金流水 {flow_id} 不存在", status_code=404)
    return row


def _validated_cash_flow(conn, customer_id: int, values: dict[str, Any]) -> dict[str, Any]:
    date_value, period = validate_date_and_period(values["flow_date"])
    trade_id = values.get("trade_id")
    if trade_id is not None and one(conn, "SELECT 1 FROM customer_trades WHERE id = ? AND customer_id = ?", (trade_id, customer_id)) is None:
        raise AccountingError("CUSTOMER_TRADE_NOT_FOUND", f"关联交易 {trade_id} 不存在或不属于该客户公司", status_code=422)
    return {
        "trade_id": trade_id,
        "flow_date": date_value,
        "fiscal_year": int(date_value[:4]),
        "period": period,
        "direction": values["direction"],
        "amount_cents": int(values["amount_cents"]),
        "flow_type": values.get("flow_type", "PAYMENT"),
        "note": values.get("note", ""),
    }


def create_customer_cash_flow(conn, customer_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    _customer_row(conn, customer_id)
    values = _validated_cash_flow(conn, customer_id, payload)
    now = utc_now()
    with transaction(conn):
        cur = conn.execute(
            """
            INSERT INTO customer_cash_flows(customer_id, trade_id, fiscal_year, period, flow_date, direction,
                amount_cents, flow_type, note, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                customer_id,
                values["trade_id"],
                values["fiscal_year"],
                values["period"],
                values["flow_date"],
                values["direction"],
                values["amount_cents"],
                values["flow_type"],
                values["note"],
                now,
            ),
        )
        flow_id = int(cur.lastrowid)
        insert_audit(conn, "CUSTOMER_CASH_FLOW_CREATE", "customer_cash_flow", flow_id, values["period"], "system")
    return _cash_flow_response(_get_cash_flow(conn, customer_id, flow_id))


def update_customer_cash_flow(conn, customer_id: int, flow_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    current = _get_cash_flow(conn, customer_id, flow_id)
    merged = {key: current[key] for key in ("trade_id", "flow_date", "direction", "amount_cents", "flow_type", "note")}
    merged.update({key: value for key, value in payload.items() if value is not None or key == "trade_id" and value is None})
    values = _validated_cash_flow(conn, customer_id, merged)
    with transaction(conn):
        conn.execute(
            """
            UPDATE customer_cash_flows SET trade_id=?, fiscal_year=?, period=?, flow_date=?, direction=?,
              amount_cents=?, flow_type=?, note=? WHERE id=? AND customer_id=?
            """,
            (
                values["trade_id"],
                values["fiscal_year"],
                values["period"],
                values["flow_date"],
                values["direction"],
                values["amount_cents"],
                values["flow_type"],
                values["note"],
                flow_id,
                customer_id,
            ),
        )
        insert_audit(conn, "CUSTOMER_CASH_FLOW_UPDATE", "customer_cash_flow", flow_id, values["period"], "system")
    return _cash_flow_response(_get_cash_flow(conn, customer_id, flow_id))


def delete_customer_cash_flow(conn, customer_id: int, flow_id: int) -> None:
    current = _get_cash_flow(conn, customer_id, flow_id)
    with transaction(conn):
        conn.execute("DELETE FROM customer_cash_flows WHERE id = ? AND customer_id = ?", (flow_id, customer_id))
        insert_audit(conn, "CUSTOMER_CASH_FLOW_DELETE", "customer_cash_flow", flow_id, current["period"], "system")
