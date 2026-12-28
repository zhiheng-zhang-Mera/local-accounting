package main

import (
	"database/sql"
	"fmt"
	"strings"
)

const customerSelect = `SELECT a.id, a.code, a.name, a.is_active, c.contact_name, c.phone, c.remark,
	c.created_at, c.updated_at, t.continuous_total_cents, t.total_sales_cents,
	t.total_purchases_cents, t.total_freight_cents, t.total_cost_cents,
	t.total_profit_cents, t.total_cash_in_cents, t.total_cash_out_cents,
	t.receivable_cents, t.payable_cents
	FROM aux_items a JOIN customer_companies c ON c.aux_item_id = a.id
	JOIN customer_company_totals t ON t.customer_id = a.id WHERE a.aux_type = 'customer'`

func customerCompany(row map[string]any) map[string]any {
	return map[string]any{
		"id": toInt(row["id"]), "code": toStr(row["code"]), "name": toStr(row["name"]),
		"contact_name": toStr(row["contact_name"]), "phone": toStr(row["phone"]), "remark": toStr(row["remark"]),
		"is_active": boolInt(row["is_active"]), "created_at": toStr(row["created_at"]), "updated_at": toStr(row["updated_at"]),
	}
}

func customerTotals(row map[string]any) map[string]any {
	receivable, payable := toInt(row["receivable_cents"]), toInt(row["payable_cents"])
	status := "SETTLED"
	hasDebt := false
	if receivable > 0 && payable > 0 {
		hasDebt, status = true, "BOTH"
	} else if receivable > 0 {
		hasDebt, status = true, "CUSTOMER_OWES"
	} else if payable > 0 {
		hasDebt, status = true, "WE_OWE"
	}
	return map[string]any{
		"continuous_total_cents": toInt(row["continuous_total_cents"]), "total_sales_cents": toInt(row["total_sales_cents"]),
		"total_purchases_cents": toInt(row["total_purchases_cents"]), "total_freight_cents": toInt(row["total_freight_cents"]),
		"total_cost_cents": toInt(row["total_cost_cents"]), "total_profit_cents": toInt(row["total_profit_cents"]),
		"total_cash_in_cents": toInt(row["total_cash_in_cents"]), "total_cash_out_cents": toInt(row["total_cash_out_cents"]),
		"receivable_cents": receivable, "payable_cents": payable, "has_debt": hasDebt, "debt_status": status,
	}
}

func getCustomerRow(q dbtx, id int64) (map[string]any, error) {
	row, err := queryOne(q, customerSelect+" AND a.id = ?", id)
	if err != nil {
		return nil, err
	}
	if row == nil {
		return nil, apiErrStatus(404, "CUSTOMER_NOT_FOUND", "客户公司 %d 不存在", id)
	}
	return row, nil
}

func listCustomerCompanies(q dbtx, keyword string, activeOnly bool, page, pageSize int) (map[string]any, error) {
	where := "1=1"
	var args []any
	if keyword != "" {
		where += " AND (a.code LIKE ? OR a.name LIKE ? OR c.contact_name LIKE ?)"
		like := "%" + keyword + "%"
		args = append(args, like, like, like)
	}
	if activeOnly {
		where += " AND a.is_active = 1"
	}
	count, err := queryOne(q, "SELECT COUNT(*) AS c FROM aux_items a JOIN customer_companies c ON c.aux_item_id=a.id WHERE a.aux_type='customer' AND "+where, args...)
	if err != nil {
		return nil, err
	}
	offset := (page - 1) * pageSize
	rows, err := queryMaps(q, customerSelect+" AND "+where+" ORDER BY a.code, a.id LIMIT ? OFFSET ?", append(args, pageSize, offset)...)
	if err != nil {
		return nil, err
	}
	items := make([]map[string]any, 0, len(rows))
	for _, r := range rows {
		item := customerCompany(r)
		item["lifetime_totals"] = customerTotals(r)
		items = append(items, item)
	}
	return map[string]any{"items": items, "total": toInt(count["c"]), "page": page, "page_size": pageSize}, nil
}

func getCustomerCompany(q dbtx, id int64) (map[string]any, error) {
	row, err := getCustomerRow(q, id)
	if err != nil {
		return nil, err
	}
	return customerCompany(row), nil
}

func createCustomerCompany(db *sql.DB, payload map[string]any) (map[string]any, error) {
	code, name := toStr(payload["code"]), strings.TrimSpace(toStr(payload["name"]))
	if code == "" || name == "" {
		return nil, apiErr("VALIDATION_ERROR", "客户编码与名称不能为空")
	}
	existing, err := queryOne(db, "SELECT 1 FROM aux_items WHERE aux_type='customer' AND code = ?", code)
	if err != nil {
		return nil, err
	}
	if existing != nil {
		return nil, apiErrStatus(409, "CUSTOMER_CODE_EXISTS", "客户公司编码 %s 已存在", code)
	}
	now := nowUTC()
	var id int64
	err = beginTx(db, func(tx *sql.Tx) error {
		active := true
		if v, ok := payload["is_active"]; ok {
			active = truthy(v)
		}
		res, err := tx.Exec("INSERT INTO aux_items(aux_type,code,name,is_active,created_at) VALUES('customer',?,?,?,?)", code, name, boolIntVal(active), now)
		if err != nil {
			return err
		}
		id, _ = res.LastInsertId()
		if _, err := tx.Exec("UPDATE customer_companies SET contact_name=?,phone=?,remark=?,updated_at=? WHERE aux_item_id=?", toStr(payload["contact_name"]), toStr(payload["phone"]), toStr(payload["remark"]), now, id); err != nil {
			return err
		}
		return insertAudit(tx, "CUSTOMER_CREATE", "customer_company", id, nil, "system", map[string]any{"code": code})
	})
	if err != nil {
		return nil, err
	}
	return getCustomerCompany(db, id)
}

func updateCustomerCompany(db *sql.DB, id int64, payload map[string]any) (map[string]any, error) {
	row, err := getCustomerRow(db, id)
	if err != nil {
		return nil, err
	}
	pick := func(key string, fallback any) any {
		if v, ok := payload[key]; ok && v != nil {
			return v
		}
		return fallback
	}
	now := nowUTC()
	err = beginTx(db, func(tx *sql.Tx) error {
		if _, err := tx.Exec("UPDATE aux_items SET name=?, is_active=? WHERE id=?", toStr(pick("name", row["name"])), boolIntVal(truthy(pick("is_active", boolInt(row["is_active"])))), id); err != nil {
			return err
		}
		if _, err := tx.Exec("UPDATE customer_companies SET contact_name=?, phone=?, remark=?, updated_at=? WHERE aux_item_id=?", toStr(pick("contact_name", row["contact_name"])), toStr(pick("phone", row["phone"])), toStr(pick("remark", row["remark"])), now, id); err != nil {
			return err
		}
		return insertAudit(tx, "CUSTOMER_UPDATE", "customer_company", id, nil, "system", payload)
	})
	if err != nil {
		return nil, err
	}
	return getCustomerCompany(db, id)
}

func customerPeriodTotals(q dbtx, customerID int64, fiscalYear *int, period *string) (map[string]any, error) {
	tradeWhere, cashWhere := "customer_id = ?", "customer_id = ?"
	args := []any{customerID}
	scope := "LIFETIME"
	if fiscalYear != nil {
		scope = "ANNUAL"
		tradeWhere += " AND fiscal_year = ?"
		cashWhere += " AND fiscal_year = ?"
		args = append(args, *fiscalYear)
	}
	if period != nil {
		scope = "MONTHLY"
		tradeWhere += " AND period = ?"
		cashWhere += " AND period = ?"
		args = append(args, *period)
	}
	tradeSQL := fmt.Sprintf(`SELECT COALESCE(SUM(CASE WHEN trade_type='SELL' THEN total_amount_cents ELSE 0 END),0) AS sales,
		COALESCE(SUM(CASE WHEN trade_type='BUY' THEN total_amount_cents ELSE 0 END),0) AS purchases,
		COALESCE(SUM(freight_cents),0) AS freight, COALESCE(SUM(CASE WHEN trade_type='SELL' THEN cost_cents ELSE 0 END),0) AS cost,
		COALESCE(SUM(profit_cents),0) AS profit FROM customer_trades WHERE %s`, tradeWhere)
	trade, err := queryOne(q, tradeSQL, args...)
	if err != nil {
		return nil, err
	}
	cashSQL := fmt.Sprintf(`SELECT COALESCE(SUM(CASE WHEN direction='IN' THEN amount_cents ELSE 0 END),0) AS cash_in,
		COALESCE(SUM(CASE WHEN direction='OUT' THEN amount_cents ELSE 0 END),0) AS cash_out FROM customer_cash_flows WHERE %s`, cashWhere)
	cash, err := queryOne(q, cashSQL, args...)
	if err != nil {
		return nil, err
	}
	var fy any
	if fiscalYear != nil {
		fy = *fiscalYear
	} else if period != nil {
		fy = int(toInt((*period)[:4]))
	}
	var per any
	if period != nil {
		per = *period
	}
	return map[string]any{
		"scope": scope, "fiscal_year": fy, "period": per,
		"total_trade_cents": toInt(trade["sales"]) + toInt(trade["purchases"]), "total_sales_cents": toInt(trade["sales"]),
		"total_purchases_cents": toInt(trade["purchases"]), "total_freight_cents": toInt(trade["freight"]),
		"total_cost_cents": toInt(trade["cost"]), "total_profit_cents": toInt(trade["profit"]),
		"total_cash_in_cents": toInt(cash["cash_in"]), "total_cash_out_cents": toInt(cash["cash_out"]),
	}, nil
}

func getCustomerSummary(q dbtx, id int64, fiscalYear int, period string) (map[string]any, error) {
	if err := requirePeriod(period); err != nil {
		return nil, err
	}
	if int(toInt(period[:4])) != fiscalYear {
		return nil, apiErr("INVALID_PERIOD", "period 的年份必须与 fiscal_year 一致")
	}
	row, err := getCustomerRow(q, id)
	if err != nil {
		return nil, err
	}
	annual, err := customerPeriodTotals(q, id, &fiscalYear, nil)
	if err != nil {
		return nil, err
	}
	monthly, err := customerPeriodTotals(q, id, &fiscalYear, &period)
	if err != nil {
		return nil, err
	}
	return map[string]any{"company": customerCompany(row), "lifetime_totals": customerTotals(row), "annual_totals": annual, "monthly_totals": monthly, "as_of_period": period}, nil
}

func tradeResponse(row map[string]any) map[string]any {
	out := map[string]any{}
	for k, v := range row {
		out[k] = v
	}
	return out
}

func computedTrade(values map[string]any) (map[string]any, error) {
	date := toStr(values["trade_date"])
	if err := validDate(date); err != nil {
		return nil, err
	}
	typ := toStr(values["trade_type"])
	if typ != "BUY" && typ != "SELL" {
		return nil, apiErr("CUSTOMER_TRADE_INVALID", "交易类型必须为 BUY 或 SELL")
	}
	qty := toInt(values["quantity"])
	if qty <= 0 {
		return nil, apiErr("CUSTOMER_TRADE_INVALID", "数量必须为正整数")
	}
	price := toInt(values["unit_price_cents"])
	freight, cost := toInt(values["freight_cents"]), toInt(values["cost_cents"])
	if price < 0 || freight < 0 || cost < 0 {
		return nil, apiErr("CUSTOMER_TRADE_INVALID", "金额不能为负数")
	}
	if typ == "BUY" && cost != 0 {
		return nil, apiErr("CUSTOMER_TRADE_INVALID", "买入交易的销售成本必须为 0")
	}
	total := qty * price
	profit := int64(0)
	if typ == "SELL" {
		profit = total - cost - freight
	}
	name := strings.TrimSpace(toStr(values["product_name"]))
	if name == "" {
		return nil, apiErr("CUSTOMER_TRADE_INVALID", "商品名称不能为空")
	}
	return map[string]any{
		"fiscal_year": int(toInt(date[:4])), "period": date[:7], "trade_date": date, "trade_type": typ,
		"product_code": toStr(values["product_code"]), "product_name": name, "unit": strings.TrimSpace(toStr(values["unit"])),
		"quantity": qty, "unit_price_cents": price, "total_amount_cents": total, "freight_cents": freight,
		"cost_cents": cost, "profit_cents": profit, "note": toStr(values["note"]),
	}, nil
}

type tradeFilters struct {
	fiscalYear *int
	period     *string
	keyword    string
	tradeType  string
	from       string
	to         string
}

func listCustomerTrades(q dbtx, id int64, filters tradeFilters, page, pageSize int) (map[string]any, error) {
	if _, err := getCustomerRow(q, id); err != nil {
		return nil, err
	}
	where := "customer_id = ?"
	args := []any{id}
	if filters.fiscalYear != nil {
		where += " AND fiscal_year = ?"
		args = append(args, *filters.fiscalYear)
	}
	if filters.period != nil {
		if err := requirePeriod(*filters.period); err != nil {
			return nil, err
		}
		where += " AND period = ?"
		args = append(args, *filters.period)
	}
	if filters.tradeType != "" {
		if filters.tradeType != "BUY" && filters.tradeType != "SELL" {
			return nil, apiErr("VALIDATION_ERROR", "交易类型必须为 BUY 或 SELL")
		}
		where += " AND trade_type = ?"
		args = append(args, filters.tradeType)
	}
	if filters.from != "" {
		if err := validDate(filters.from); err != nil {
			return nil, err
		}
		where += " AND trade_date >= ?"
		args = append(args, filters.from)
	}
	if filters.to != "" {
		if err := validDate(filters.to); err != nil {
			return nil, err
		}
		where += " AND trade_date <= ?"
		args = append(args, filters.to)
	}
	if filters.from != "" && filters.to != "" && filters.from > filters.to {
		return nil, apiErr("VALIDATION_ERROR", "起始日期不能晚于截止日期")
	}
	if keyword := strings.TrimSpace(filters.keyword); keyword != "" {
		where += " AND (instr(lower(product_name), lower(?)) > 0 OR instr(lower(product_code), lower(?)) > 0 OR instr(lower(note), lower(?)) > 0)"
		args = append(args, keyword, keyword, keyword)
	}
	count, err := queryOne(q, "SELECT COUNT(*) AS c FROM customer_trades WHERE "+where, args...)
	if err != nil {
		return nil, err
	}
	rows, err := queryMaps(q, "SELECT * FROM customer_trades WHERE "+where+" ORDER BY trade_date DESC, id DESC LIMIT ? OFFSET ?", append(args, pageSize, (page-1)*pageSize)...)
	if err != nil {
		return nil, err
	}
	items := make([]map[string]any, 0, len(rows))
	for _, r := range rows {
		items = append(items, tradeResponse(r))
	}
	return map[string]any{"items": items, "total": toInt(count["c"]), "page": page, "page_size": pageSize}, nil
}

func getCustomerTrade(q dbtx, customerID, tradeID int64) (map[string]any, error) {
	row, err := queryOne(q, "SELECT * FROM customer_trades WHERE id = ? AND customer_id = ?", tradeID, customerID)
	if err != nil {
		return nil, err
	}
	if row == nil {
		return nil, apiErrStatus(404, "CUSTOMER_TRADE_NOT_FOUND", "客户交易 %d 不存在", tradeID)
	}
	return row, nil
}

func createCustomerTrade(db *sql.DB, customerID int64, payload map[string]any) (map[string]any, error) {
	if _, err := getCustomerRow(db, customerID); err != nil {
		return nil, err
	}
	v, err := computedTrade(payload)
	if err != nil {
		return nil, err
	}
	now := nowUTC()
	var id int64
	err = beginTx(db, func(tx *sql.Tx) error {
		res, err := tx.Exec(`INSERT INTO customer_trades(customer_id,fiscal_year,period,trade_date,trade_type,product_code,product_name,unit,quantity,unit_price_cents,total_amount_cents,freight_cents,cost_cents,profit_cents,note,created_at,updated_at)
			VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)`, customerID, v["fiscal_year"], v["period"], v["trade_date"], v["trade_type"], v["product_code"], v["product_name"], v["unit"], v["quantity"], v["unit_price_cents"], v["total_amount_cents"], v["freight_cents"], v["cost_cents"], v["profit_cents"], v["note"], now, now)
		if err != nil {
			return err
		}
		id, _ = res.LastInsertId()
		return insertAudit(tx, "CUSTOMER_TRADE_CREATE", "customer_trade", id, v["period"], "system", nil)
	})
	if err != nil {
		return nil, err
	}
	return getCustomerTrade(db, customerID, id)
}

func updateCustomerTrade(db *sql.DB, customerID, tradeID int64, payload map[string]any) (map[string]any, error) {
	var updated map[string]any
	err := beginTx(db, func(tx *sql.Tx) error {
		current, err := getCustomerTrade(tx, customerID, tradeID)
		if err != nil {
			return err
		}
		for key, value := range payload {
			if value != nil {
				current[key] = value
			}
		}
		v, err := computedTrade(current)
		if err != nil {
			return err
		}
		_, err = tx.Exec(`UPDATE customer_trades SET fiscal_year=?,period=?,trade_date=?,trade_type=?,product_code=?,product_name=?,unit=?,quantity=?,unit_price_cents=?,total_amount_cents=?,freight_cents=?,cost_cents=?,profit_cents=?,note=?,updated_at=? WHERE id=? AND customer_id=?`,
			v["fiscal_year"], v["period"], v["trade_date"], v["trade_type"], v["product_code"], v["product_name"], v["unit"], v["quantity"], v["unit_price_cents"], v["total_amount_cents"], v["freight_cents"], v["cost_cents"], v["profit_cents"], v["note"], nowUTC(), tradeID, customerID)
		if err != nil {
			return err
		}
		if err := insertAudit(tx, "CUSTOMER_TRADE_UPDATE", "customer_trade", tradeID, v["period"], "system", nil); err != nil {
			return err
		}
		updated, err = getCustomerTrade(tx, customerID, tradeID)
		return err
	})
	if err != nil {
		return nil, err
	}
	return updated, nil
}

func deleteCustomerTrade(db *sql.DB, customerID, tradeID int64) error {
	return beginTx(db, func(tx *sql.Tx) error {
		current, err := getCustomerTrade(tx, customerID, tradeID)
		if err != nil {
			return err
		}
		if _, err := tx.Exec("DELETE FROM customer_trades WHERE id=? AND customer_id=?", tradeID, customerID); err != nil {
			return err
		}
		return insertAudit(tx, "CUSTOMER_TRADE_DELETE", "customer_trade", tradeID, current["period"], "system", nil)
	})
}

func getCustomerCashFlow(q dbtx, customerID, flowID int64) (map[string]any, error) {
	row, err := queryOne(q, "SELECT * FROM customer_cash_flows WHERE id=? AND customer_id=?", flowID, customerID)
	if err != nil {
		return nil, err
	}
	if row == nil {
		return nil, apiErrStatus(404, "CUSTOMER_CASH_FLOW_NOT_FOUND", "资金流水 %d 不存在", flowID)
	}
	return row, nil
}

func validateCustomerCashFlow(q dbtx, customerID int64, values map[string]any) (map[string]any, error) {
	date := toStr(values["flow_date"])
	if err := validDate(date); err != nil {
		return nil, err
	}
	tradeID := values["trade_id"]
	if tradeID != nil && toInt(tradeID) != 0 {
		exists, err := queryOne(q, "SELECT 1 FROM customer_trades WHERE id = ? AND customer_id = ?", toInt(tradeID), customerID)
		if err != nil {
			return nil, err
		}
		if exists == nil {
			return nil, apiErr("CUSTOMER_TRADE_NOT_FOUND", "关联交易 %v 不存在或不属于该客户公司", tradeID)
		}
	}
	amount := toInt(values["amount_cents"])
	if amount <= 0 {
		return nil, apiErr("VALIDATION_ERROR", "资金流水金额必须为正整数分")
	}
	direction := toStr(values["direction"])
	if direction != "IN" && direction != "OUT" {
		return nil, apiErr("VALIDATION_ERROR", "资金方向必须为 IN 或 OUT")
	}
	flowType := toStr(values["flow_type"])
	if flowType == "" {
		flowType = "PAYMENT"
	}
	return map[string]any{"trade_id": nullableInt(tradeID), "flow_date": date, "fiscal_year": int(toInt(date[:4])), "period": date[:7], "direction": direction, "amount_cents": amount, "flow_type": flowType, "note": toStr(values["note"])}, nil
}

func listCustomerCashFlows(q dbtx, id int64, fiscalYear *int, period *string, page, pageSize int) (map[string]any, error) {
	if _, err := getCustomerRow(q, id); err != nil {
		return nil, err
	}
	where := "customer_id = ?"
	args := []any{id}
	if fiscalYear != nil {
		where += " AND fiscal_year = ?"
		args = append(args, *fiscalYear)
	}
	if period != nil {
		if err := requirePeriod(*period); err != nil {
			return nil, err
		}
		where += " AND period = ?"
		args = append(args, *period)
	}
	count, err := queryOne(q, "SELECT COUNT(*) AS c FROM customer_cash_flows WHERE "+where, args...)
	if err != nil {
		return nil, err
	}
	rows, err := queryMaps(q, "SELECT * FROM customer_cash_flows WHERE "+where+" ORDER BY flow_date DESC, id DESC LIMIT ? OFFSET ?", append(args, pageSize, (page-1)*pageSize)...)
	if err != nil {
		return nil, err
	}
	if rows == nil {
		rows = []map[string]any{}
	}
	return map[string]any{"items": rows, "total": toInt(count["c"]), "page": page, "page_size": pageSize}, nil
}

func createCustomerCashFlow(db *sql.DB, customerID int64, payload map[string]any) (map[string]any, error) {
	if _, err := getCustomerRow(db, customerID); err != nil {
		return nil, err
	}
	v, err := validateCustomerCashFlow(db, customerID, payload)
	if err != nil {
		return nil, err
	}
	var id int64
	err = beginTx(db, func(tx *sql.Tx) error {
		res, err := tx.Exec(`INSERT INTO customer_cash_flows(customer_id,trade_id,fiscal_year,period,flow_date,direction,amount_cents,flow_type,note,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)`,
			customerID, v["trade_id"], v["fiscal_year"], v["period"], v["flow_date"], v["direction"], v["amount_cents"], v["flow_type"], v["note"], nowUTC())
		if err != nil {
			return err
		}
		id, _ = res.LastInsertId()
		return insertAudit(tx, "CUSTOMER_CASH_FLOW_CREATE", "customer_cash_flow", id, v["period"], "system", nil)
	})
	if err != nil {
		return nil, err
	}
	return getCustomerCashFlow(db, customerID, id)
}

func updateCustomerCashFlow(db *sql.DB, customerID, flowID int64, payload map[string]any) (map[string]any, error) {
	current, err := getCustomerCashFlow(db, customerID, flowID)
	if err != nil {
		return nil, err
	}
	merged := map[string]any{}
	for _, k := range []string{"trade_id", "flow_date", "direction", "amount_cents", "flow_type", "note"} {
		merged[k] = current[k]
	}
	for k, v := range payload {
		if v != nil || k == "trade_id" {
			merged[k] = v
		}
	}
	v, err := validateCustomerCashFlow(db, customerID, merged)
	if err != nil {
		return nil, err
	}
	err = beginTx(db, func(tx *sql.Tx) error {
		if _, err := tx.Exec(`UPDATE customer_cash_flows SET trade_id=?,fiscal_year=?,period=?,flow_date=?,direction=?,amount_cents=?,flow_type=?,note=? WHERE id=? AND customer_id=?`,
			v["trade_id"], v["fiscal_year"], v["period"], v["flow_date"], v["direction"], v["amount_cents"], v["flow_type"], v["note"], flowID, customerID); err != nil {
			return err
		}
		return insertAudit(tx, "CUSTOMER_CASH_FLOW_UPDATE", "customer_cash_flow", flowID, v["period"], "system", nil)
	})
	if err != nil {
		return nil, err
	}
	return getCustomerCashFlow(db, customerID, flowID)
}

func deleteCustomerCashFlow(db *sql.DB, customerID, flowID int64) error {
	current, err := getCustomerCashFlow(db, customerID, flowID)
	if err != nil {
		return err
	}
	return beginTx(db, func(tx *sql.Tx) error {
		if _, err := tx.Exec("DELETE FROM customer_cash_flows WHERE id=? AND customer_id=?", flowID, customerID); err != nil {
			return err
		}
		return insertAudit(tx, "CUSTOMER_CASH_FLOW_DELETE", "customer_cash_flow", flowID, current["period"], "system", nil)
	})
}
