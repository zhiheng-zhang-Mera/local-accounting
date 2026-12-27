package main

import (
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"regexp"
	"sort"
	"strings"
	"time"
)

type AccountInfo struct {
	Code, Name, Parent, Category string
	Direction                    int
	IsLeaf, IsActive             bool
	AuxTypes                     []string
}

func accountResponse(row map[string]any) map[string]any {
	out := map[string]any{}
	for k, v := range row {
		out[k] = v
	}
	out["is_leaf"] = boolInt(row["is_leaf"])
	out["is_active"] = boolInt(row["is_active"])
	var aux []string
	_ = json.Unmarshal([]byte(toStr(row["aux_types"])), &aux)
	if aux == nil {
		aux = []string{}
	}
	out["aux_types"] = aux
	return out
}

func listAccounts(q dbtx, category string, activeOnly bool) ([]map[string]any, error) {
	sqlText := "SELECT * FROM accounts WHERE 1=1"
	var args []any
	if category != "" {
		sqlText += " AND category = ?"
		args = append(args, category)
	}
	if activeOnly {
		sqlText += " AND is_active = 1"
	}
	sqlText += " ORDER BY code"
	rows, err := queryMaps(q, sqlText, args...)
	if err != nil {
		return nil, err
	}
	out := make([]map[string]any, 0, len(rows))
	for _, r := range rows {
		out = append(out, accountResponse(r))
	}
	return out, nil
}

func getAccount(q dbtx, code string) (map[string]any, error) {
	row, err := queryOne(q, "SELECT * FROM accounts WHERE code = ?", code)
	if err != nil {
		return nil, err
	}
	if row == nil {
		return nil, apiErrStatus(404, "ACCOUNT_NOT_FOUND", "科目 %s 不存在", code)
	}
	return accountResponse(row), nil
}

var accountCodeRe = regexp.MustCompile(`^[0-9]{4,12}$`)

func accountInfos(q dbtx) ([]AccountInfo, error) {
	rows, err := queryMaps(q, "SELECT * FROM accounts ORDER BY code")
	if err != nil {
		return nil, err
	}
	out := make([]AccountInfo, 0, len(rows))
	for _, r := range rows {
		var aux []string
		_ = json.Unmarshal([]byte(toStr(r["aux_types"])), &aux)
		out = append(out, AccountInfo{
			Code: toStr(r["code"]), Name: toStr(r["name"]), Parent: toStr(r["parent_code"]),
			Category: toStr(r["category"]), Direction: int(toInt(r["direction"])),
			IsLeaf: boolInt(r["is_leaf"]), IsActive: boolInt(r["is_active"]), AuxTypes: aux,
		})
	}
	return out, nil
}

func accountTree(accounts []AccountInfo) (map[string]AccountInfo, map[string][]string) {
	byCode := map[string]AccountInfo{}
	children := map[string][]string{}
	for _, a := range accounts {
		byCode[a.Code] = a
		if a.Parent != "" {
			children[a.Parent] = append(children[a.Parent], a.Code)
		}
	}
	leafMap := map[string][]string{}
	var descendants func(code string) []string
	descendants = func(code string) []string {
		a, ok := byCode[code]
		if !ok {
			return []string{}
		}
		if a.IsLeaf {
			return []string{code}
		}
		var out []string
		for _, child := range children[code] {
			out = append(out, descendants(child)...)
		}
		if out == nil {
			return []string{}
		}
		return out
	}
	for code := range byCode {
		leafMap[code] = descendants(code)
	}
	return byCode, leafMap
}

func cashLeafCodes(accounts []AccountInfo) map[string]bool {
	_, leafMap := accountTree(accounts)
	out := map[string]bool{}
	for _, root := range []string{"1001", "1002", "1012"} {
		for _, code := range leafMap[root] {
			out[code] = true
		}
	}
	return out
}

func listAuxItems(q dbtx, auxType string, activeOnly bool) ([]map[string]any, error) {
	sqlText := "SELECT id, aux_type, code, name, is_active, created_at FROM aux_items WHERE 1=1"
	var args []any
	if auxType != "" {
		sqlText += " AND aux_type = ?"
		args = append(args, auxType)
	}
	if activeOnly {
		sqlText += " AND is_active = 1"
	}
	sqlText += " ORDER BY aux_type, code, id"
	rows, err := queryMaps(q, sqlText, args...)
	if err != nil {
		return nil, err
	}
	for _, r := range rows {
		r["is_active"] = boolInt(r["is_active"])
	}
	return rows, nil
}

func getAuxItem(q dbtx, id int64) (map[string]any, error) {
	row, err := queryOne(q, "SELECT id, aux_type, code, name, is_active, created_at FROM aux_items WHERE id = ?", id)
	if err != nil {
		return nil, err
	}
	if row == nil {
		return nil, apiErrStatus(404, "AUX_NOT_FOUND", "辅助核算项 %d 不存在", id)
	}
	row["is_active"] = boolInt(row["is_active"])
	return row, nil
}

func auxItemMap(q dbtx) (map[int64]map[string]any, error) {
	rows, err := queryMaps(q, "SELECT * FROM aux_items")
	if err != nil {
		return nil, err
	}
	out := map[int64]map[string]any{}
	for _, r := range rows {
		out[toInt(r["id"])] = r
	}
	return out, nil
}

func cashFlowCodes(q dbtx) (map[string]bool, error) {
	rows, err := queryMaps(q, "SELECT code FROM cash_flow_items")
	if err != nil {
		return nil, err
	}
	out := map[string]bool{}
	for _, r := range rows {
		out[toStr(r["code"])] = true
	}
	return out, nil
}

func splitRaw(raw int64) (int64, int64) {
	if raw >= 0 {
		return raw, 0
	}
	return 0, -raw
}

func validDate(value string) error {
	if len(value) != 10 {
		return apiErr("INVALID_DATE", "日期格式必须为 YYYY-MM-DD")
	}
	if _, err := time.Parse("2006-01-02", value); err != nil {
		return apiErr("INVALID_DATE", "无效日期：%s", value)
	}
	return nil
}

func requirePeriod(period string) error {
	if !isPeriod(period) {
		return apiErr("INVALID_PERIOD", "期间格式必须为 YYYY-MM")
	}
	return nil
}

func checkAuxForAccount(account AccountInfo, auxID any, items map[int64]map[string]any) error {
	hasAux := false
	id := int64(0)
	if auxID != nil {
		if n := toInt(auxID); n != 0 {
			hasAux, id = true, n
		}
	}
	if len(account.AuxTypes) > 0 {
		if !hasAux {
			return apiErr("AUX_REQUIRED", "科目 %s %s 必须指定辅助核算项（%s）", account.Code, account.Name, strings.Join(account.AuxTypes, "/"))
		}
		item := items[id]
		if item == nil {
			return apiErr("AUX_NOT_FOUND", "辅助核算项 %d 不存在", id)
		}
		if !boolInt(item["is_active"]) {
			return apiErr("AUX_INACTIVE", "辅助核算项 %s 已停用", toStr(item["name"]))
		}
		allowed := false
		for _, typ := range account.AuxTypes {
			if typ == toStr(item["aux_type"]) {
				allowed = true
			}
		}
		if !allowed {
			return apiErr("AUX_TYPE_MISMATCH", "科目 %s 需要 %s 辅助核算，所选辅助项类型为 %s", account.Code, strings.Join(account.AuxTypes, "/"), toStr(item["aux_type"]))
		}
	} else if hasAux {
		return apiErr("AUX_NOT_ALLOWED", "科目 %s %s 未启用辅助核算，不能指定辅助项", account.Code, account.Name)
	}
	return nil
}

func normalizeLines(raw []any) []map[string]any {
	out := make([]map[string]any, 0, len(raw))
	for _, r := range raw {
		m, _ := r.(map[string]any)
		if m == nil {
			m = map[string]any{}
		}
		out = append(out, map[string]any{
			"summary": toStr(m["summary"]), "account_code": toStr(m["account_code"]),
			"aux_item_id": nullableInt(m["aux_item_id"]), "debit_cents": toInt(m["debit_cents"]),
			"credit_cents": toInt(m["credit_cents"]), "cash_flow_code": nullableString(m["cash_flow_code"]),
		})
	}
	return out
}

func nullableInt(v any) any {
	if v == nil {
		return nil
	}
	if n := toInt(v); n != 0 {
		return n
	}
	return nil
}

func validateVoucherLines(q dbtx, lines []map[string]any) error {
	if len(lines) < 2 {
		return apiErr("VOUCHER_TOO_FEW_LINES", "凭证至少需要两条分录")
	}
	infos, err := accountInfos(q)
	if err != nil {
		return err
	}
	byCode, _ := accountTree(infos)
	cashLeaves := cashLeafCodes(infos)
	auxMap, err := auxItemMap(q)
	if err != nil {
		return err
	}
	codes, err := cashFlowCodes(q)
	if err != nil {
		return err
	}
	var debitTotal, creditTotal int64
	var cashLines []int
	tagged := []int{}
	missing := []int{}
	for i, line := range lines {
		lineNo := i + 1
		debit, credit := toInt(line["debit_cents"]), toInt(line["credit_cents"])
		if debit < 0 || credit < 0 || (debit > 0) == (credit > 0) {
			return apiErr("LINE_AMOUNT_INVALID", "第 %d 行必须且只能一方金额大于 0", lineNo)
		}
		if strings.TrimSpace(toStr(line["summary"])) == "" {
			return apiErr("LINE_SUMMARY_REQUIRED", "第 %d 行摘要不能为空", lineNo)
		}
		code := toStr(line["account_code"])
		account, ok := byCode[code]
		if !ok {
			return apiErr("ACCOUNT_NOT_FOUND", "第 %d 行科目 %s 不存在", lineNo, code)
		}
		if !account.IsActive {
			return apiErr("ACCOUNT_INACTIVE", "第 %d 行科目 %s %s 已停用", lineNo, account.Code, account.Name)
		}
		if !account.IsLeaf {
			return apiErr("ACCOUNT_NOT_LEAF", "第 %d 行科目 %s %s 不是末级科目", lineNo, account.Code, account.Name)
		}
		if err := checkAuxForAccount(account, line["aux_item_id"], auxMap); err != nil {
			return err
		}
		cf := line["cash_flow_code"]
		if cf != nil && toStr(cf) != "" && !codes[toStr(cf)] {
			return apiErr("CASH_FLOW_NOT_FOUND", "第 %d 行现金流量项目 %s 不存在", lineNo, toStr(cf))
		}
		if cashLeaves[code] {
			cashLines = append(cashLines, lineNo)
			if cf != nil && toStr(cf) != "" {
				tagged = append(tagged, lineNo)
			}
		} else if cf != nil && toStr(cf) != "" {
			return apiErr("CASH_FLOW_NOT_ALLOWED", "第 %d 行不是库存现金/银行存款/其他货币资金科目，不能指定现金流量项目", lineNo)
		}
		debitTotal += debit
		creditTotal += credit
	}
	if debitTotal != creditTotal {
		e := apiErr("VOUCHER_UNBALANCED", "借贷不平衡：借方合计 %d 分，贷方合计 %d 分", debitTotal, creditTotal)
		e.Details = map[string]any{"debit_total_cents": debitTotal, "credit_total_cents": creditTotal}
		return e
	}
	if len(cashLines) > 0 {
		if len(cashLines) == len(lines) {
			if len(tagged) > 0 {
				e := apiErr("CASH_FLOW_NOT_ALLOWED_INTERNAL", "纯内部资金划转不应指定现金流量项目")
				e.Details = map[string]any{"line_nos": tagged}
				return e
			}
		} else if len(missing) > 0 {
			// missing is computed below in a second scan to keep order deterministic
		}
		if len(cashLines) != len(lines) {
			for _, no := range cashLines {
				cf := lines[no-1]["cash_flow_code"]
				if cf == nil || toStr(cf) == "" {
					missing = append(missing, no)
				}
			}
			if len(missing) > 0 {
				e := apiErr("CASH_FLOW_REQUIRED", "涉及现金类科目的非内部划转必须为现金类分录指定现金流量项目")
				e.Details = map[string]any{"line_nos": missing}
				return e
			}
		}
	}
	return nil
}

func venueCodeOK(word string) bool {
	return word == "记" || word == "收" || word == "付" || word == "转"
}

func ensurePeriod(q dbtx, period string) error {
	_, err := q.Exec("INSERT OR IGNORE INTO accounting_periods(period, is_closed) VALUES (?, 0)", period)
	return err
}

func periodLocked(q dbtx, period string) (bool, error) {
	row, err := queryOne(q, "SELECT 1 AS hit FROM accounting_periods WHERE is_closed = 1 AND period >= ? LIMIT 1", period)
	return row != nil, err
}

func requireOpenPeriod(q dbtx, period string) error {
	locked, err := periodLocked(q, period)
	if err != nil {
		return err
	}
	if locked {
		return apiErrStatus(409, "PERIOD_CLOSED", "期间 %s 已结账（或存在更晚已结账期间），禁止修改", period)
	}
	return nil
}

func listPeriods(q dbtx) ([]map[string]any, error) {
	rows, err := queryMaps(q, "SELECT period, is_closed, closed_at FROM accounting_periods ORDER BY period")
	for _, r := range rows {
		r["is_closed"] = boolInt(r["is_closed"])
	}
	return rows, err
}

func getOpeningView(q dbtx, fiscalYear int) (map[string]any, error) {
	if fiscalYear < 2000 || fiscalYear > 9999 {
		return nil, apiErr("INVALID_FISCAL_YEAR", "会计年度超出有效范围")
	}
	rows, err := queryMaps(q, `
		SELECT ob.account_code, CASE WHEN ob.aux_item_id = 0 THEN NULL ELSE ob.aux_item_id END AS aux_item_id,
		       ob.opening_cents, a.direction
		FROM opening_balances ob JOIN accounts a ON a.code = ob.account_code
		WHERE ob.fiscal_year = ? ORDER BY ob.account_code, ob.aux_item_id`, fiscalYear)
	if err != nil {
		return nil, err
	}
	var dt, ct int64
	items := make([]map[string]any, 0, len(rows))
	for _, r := range rows {
		raw := toInt(r["opening_cents"]) * toInt(r["direction"])
		d, c := splitRaw(raw)
		dt += d
		ct += c
		items = append(items, map[string]any{"account_code": toStr(r["account_code"]), "aux_item_id": r["aux_item_id"], "opening_cents": toInt(r["opening_cents"])})
	}
	return map[string]any{
		"fiscal_year": fiscalYear, "items": items,
		"summary": map[string]any{"debit_total_cents": dt, "credit_total_cents": ct, "difference_cents": dt - ct, "balanced": dt == ct},
	}, nil
}

func getOpeningBalances(q dbtx, fiscalYear int) (map[string]any, error) { return getOpeningView(q, fiscalYear) }

func getMonthlyOpeningView(q dbtx, period string) (map[string]any, error) {
	record, err := queryOne(q, "SELECT MIN(recorded_at) AS recorded_at FROM monthly_opening_records WHERE period = ?", period)
	if err != nil {
		return nil, err
	}
	if record == nil || record["recorded_at"] == nil {
		return nil, nil
	}
	rows, err := queryMaps(q, `SELECT mr.account_code, CASE WHEN mr.aux_item_id=0 THEN NULL ELSE mr.aux_item_id END AS aux_item_id,
		mr.opening_cents, a.direction FROM monthly_opening_records mr JOIN accounts a ON a.code=mr.account_code WHERE mr.period=? ORDER BY mr.account_code, mr.aux_item_id`, period)
	if err != nil {
		return nil, err
	}
	var dt, ct int64
	items := make([]map[string]any, 0, len(rows))
	for _, r := range rows {
		raw := toInt(r["opening_cents"]) * toInt(r["direction"])
		d, c := splitRaw(raw)
		dt += d
		ct += c
		items = append(items, map[string]any{"account_code": toStr(r["account_code"]), "aux_item_id": r["aux_item_id"], "opening_cents": toInt(r["opening_cents"])})
	}
	return map[string]any{"fiscal_year": int(toInt(period[:4])), "period": period, "items": items, "summary": map[string]any{"debit_total_cents": dt, "credit_total_cents": ct, "difference_cents": dt - ct, "balanced": dt == ct}, "recorded_at": toStr(record["recorded_at"])}, nil
}

func getMonthlyOpening(q dbtx, period string) (map[string]any, error) {
	if err := requirePeriod(period); err != nil {
		return nil, err
	}
	view, err := getMonthlyOpeningView(q, period)
	if err != nil {
		return nil, err
	}
	if view == nil {
		return nil, apiErrStatus(404, "MONTH_OPENING_NOT_FOUND", "月度期初快照 %s 尚未生成", period)
	}
	return view, nil
}

func rebuildMonthlyOpening(db *sql.DB, period string) (map[string]any, error) {
	if err := requirePeriod(period); err != nil {
		return nil, err
	}
	fy := int(toInt(period[:4]))
	infos, err := accountInfos(db)
	if err != nil {
		return nil, err
	}
	byCode := map[string]AccountInfo{}
	for _, a := range infos {
		byCode[a.Code] = a
	}
	annual, err := getOpeningView(db, fy)
	if err != nil {
		return nil, err
	}
	amounts := map[balanceKey]int64{}
	for _, item := range annual["items"].([]map[string]any) {
		code := toStr(item["account_code"])
		amounts[balanceKey{code, toInt(item["aux_item_id"])}] = toInt(item["opening_cents"]) * int64(byCode[code].Direction)
	}
	movRows, err := queryMaps(db, `SELECT vl.account_code, COALESCE(vl.aux_item_id,0) AS aux_item_id, SUM(vl.debit_cents-vl.credit_cents) AS raw
		FROM voucher_lines vl JOIN vouchers v ON v.id=vl.voucher_id WHERE v.status='POSTED' AND v.period >= ? AND v.period < ?
		GROUP BY vl.account_code, COALESCE(vl.aux_item_id,0)`, fmt.Sprintf("%04d-01", fy), period)
	if err != nil {
		return nil, err
	}
	for _, r := range movRows {
		k := balanceKey{toStr(r["account_code"]), toInt(r["aux_item_id"])}
		amounts[k] += toInt(r["raw"])
	}
	now := nowUTC()
	err = beginTx(db, func(tx *sql.Tx) error {
		if _, err := tx.Exec("DELETE FROM monthly_opening_records WHERE period = ?", period); err != nil {
			return err
		}
		for k, raw := range amounts {
			natural := raw * int64(byCode[k.code].Direction)
			if natural == 0 {
				continue
			}
			if _, err := tx.Exec("INSERT INTO monthly_opening_records(period,fiscal_year,account_code,aux_item_id,opening_cents,recorded_at) VALUES(?,?,?,?,?,?)", period, fy, k.code, k.aux, natural, now); err != nil {
				return err
			}
		}
		return nil
	})
	if err != nil {
		return nil, err
	}
	return getMonthlyOpening(db, period)
}

func openingTrialSummary(q dbtx, fiscalYear int) (map[string]any, error) {
	v, err := getOpeningView(q, fiscalYear)
	if err != nil {
		return nil, err
	}
	return v["summary"].(map[string]any), nil
}

func replaceOpeningBalances(q dbtx, db *sql.DB, payload map[string]any) (map[string]any, error) {
	year := int(toInt(payload["fiscal_year"]))
	if year < 2000 || year > 9999 {
		return nil, apiErr("INVALID_FISCAL_YEAR", "会计年度超出有效范围")
	}
	row, err := queryOne(q, "SELECT 1 FROM vouchers WHERE status = 'POSTED' AND period >= ? LIMIT 1", fmt.Sprintf("%04d-01", year))
	if err != nil {
		return nil, err
	}
	if row != nil {
		return nil, apiErrStatus(409, "OPENING_LOCKED", "该年度或更晚年度已有已过账凭证，不能再修改年度期初余额")
	}
	infos, err := accountInfos(q)
	if err != nil {
		return nil, err
	}
	byCode := map[string]AccountInfo{}
	for _, a := range infos {
		byCode[a.Code] = a
	}
	auxMap, err := auxItemMap(q)
	if err != nil {
		return nil, err
	}
	type key struct {
		code string
		aux  int64
	}
	normalized := map[key]int64{}
	items, _ := payload["items"].([]any)
	for _, raw := range items {
		item, _ := raw.(map[string]any)
		code := toStr(item["account_code"])
		account, ok := byCode[code]
		if !ok {
			return nil, apiErr("ACCOUNT_NOT_FOUND", "科目 %s 不存在", code)
		}
		if !account.IsLeaf {
			return nil, apiErr("ACCOUNT_NOT_LEAF", "科目 %s %s 不是末级科目", code, account.Name)
		}
		if !account.IsActive {
			return nil, apiErr("ACCOUNT_INACTIVE", "科目 %s %s 已停用", code, account.Name)
		}
		if err := checkAuxForAccount(account, item["aux_item_id"], auxMap); err != nil {
			return nil, err
		}
		k := key{code, toInt(item["aux_item_id"])}
		if _, exists := normalized[k]; exists {
			return nil, apiErr("DUPLICATE_OPENING_ROW", "科目 %s 的辅助项期初余额重复", code)
		}
		normalized[k] = toInt(item["opening_cents"])
	}
	now := nowUTC()
	err = beginTx(db, func(tx *sql.Tx) error {
		if _, err := tx.Exec("DELETE FROM opening_balances WHERE fiscal_year = ?", year); err != nil {
			return err
		}
		for k, amount := range normalized {
			if _, err := tx.Exec("INSERT INTO opening_balances(fiscal_year, account_code, aux_item_id, opening_cents, updated_at) VALUES (?, ?, ?, ?, ?)", year, k.code, k.aux, amount, now); err != nil {
				return err
			}
		}
		if _, err := tx.Exec("DELETE FROM monthly_opening_records WHERE fiscal_year = ?", year); err != nil {
			return err
		}
		return insertAudit(tx, "OPENING_REPLACE", "opening_balance", year, nil, "system", map[string]any{"row_count": len(normalized)})
	})
	if err != nil {
		return nil, err
	}
	return getOpeningView(q, year)
}

func createAccount(db *sql.DB, payload map[string]any) (map[string]any, error) {
	code := toStr(payload["code"])
	if !accountCodeRe.MatchString(code) {
		return nil, apiErr("VALIDATION_ERROR", "科目编码必须为 4-12 位数字")
	}
	existing, err := queryOne(db, "SELECT code FROM accounts WHERE code = ?", code)
	if err != nil {
		return nil, err
	}
	if existing != nil {
		return nil, apiErrStatus(409, "ACCOUNT_EXISTS", "科目编码 %s 已存在", code)
	}
	name := strings.TrimSpace(toStr(payload["name"]))
	if name == "" {
		return nil, apiErr("VALIDATION_ERROR", "科目名称不能为空")
	}
	category := toStr(payload["category"])
	direction := toInt(payload["direction"])
	if direction != 1 && direction != -1 {
		return nil, apiErr("VALIDATION_ERROR", "余额方向只能为 1 或 -1")
	}
	parentCode := ""
	if payload["parent_code"] != nil {
		parentCode = toStr(payload["parent_code"])
	}
	aux := []string{}
	if rawAux, ok := payload["aux_types"].([]any); ok {
		for _, item := range rawAux {
			aux = append(aux, toStr(item))
		}
	}
	active := true
	if v, ok := payload["is_active"]; ok {
		active = truthy(v)
	}
	if parentCode != "" {
		parentRow, err := queryOne(db, "SELECT * FROM accounts WHERE code = ?", parentCode)
		if err != nil {
			return nil, err
		}
		if parentRow == nil {
			return nil, apiErr("PARENT_ACCOUNT_NOT_FOUND", "上级科目 %s 不存在", parentCode)
		}
		if !strings.HasPrefix(code, parentCode) {
			return nil, apiErr("ACCOUNT_CODE_PREFIX", "子科目编码必须以父科目编码开头")
		}
		if toStr(parentRow["category"]) != category {
			return nil, apiErr("ACCOUNT_CATEGORY_MISMATCH", "子科目类别必须与上级科目一致")
		}
		act, err := queryOne(db, "SELECT 1 FROM voucher_lines WHERE account_code = ? UNION ALL SELECT 1 FROM opening_balances WHERE account_code = ? LIMIT 1", parentCode, parentCode)
		if err != nil {
			return nil, err
		}
		if act != nil {
			return nil, apiErrStatus(409, "ACCOUNT_HAS_ACTIVITY", "上级科目已有凭证或期初余额，不能再新增下级科目")
		}
	}
	now := nowUTC()
	err = beginTx(db, func(tx *sql.Tx) error {
		if _, err := tx.Exec("INSERT INTO accounts(code,name,parent_code,category,direction,is_leaf,aux_types,is_active,created_at) VALUES(?,?,?,?,?,1,?,?,?)",
			code, name, nullableString(parentCode), category, direction, jsonText(aux), boolIntVal(active), now); err != nil {
			return err
		}
		if parentCode != "" {
			if _, err := tx.Exec("UPDATE accounts SET is_leaf = 0 WHERE code = ?", parentCode); err != nil {
				return err
			}
		}
		return insertAudit(tx, "ACCOUNT_CREATE", "account", code, nil, "system", map[string]any{"name": name})
	})
	if err != nil {
		return nil, err
	}
	return getAccount(db, code)
}

func truthy(v any) bool {
	switch x := v.(type) {
	case nil:
		return false
	case bool:
		return x
	case string:
		s := strings.ToLower(strings.TrimSpace(x))
		return s == "1" || s == "true" || s == "yes" || s == "on"
	default:
		return toInt(v) != 0
	}
}

func boolIntVal(v bool) int {
	if v {
		return 1
	}
	return 0
}

func updateAccount(db *sql.DB, code string, payload map[string]any) (map[string]any, error) {
	account, err := getAccount(db, code)
	if err != nil {
		return nil, err
	}
	name := toStr(account["name"])
	active := boolInt(account["is_active"])
	if _, ok := payload["name"]; ok && payload["name"] != nil {
		name = toStr(payload["name"])
	}
	if _, ok := payload["is_active"]; ok && payload["is_active"] != nil {
		active = truthy(payload["is_active"])
	}
	oldAux, _ := account["aux_types"].([]string)
	newAux := oldAux
	if raw, ok := payload["aux_types"]; ok && raw != nil {
		newAux = []string{}
		if arr, ok := raw.([]any); ok {
			for _, item := range arr {
				newAux = append(newAux, toStr(item))
			}
		}
		if jsonText(newAux) != jsonText(oldAux) {
			has, err := queryOne(db, "SELECT 1 FROM voucher_lines WHERE account_code = ? UNION ALL SELECT 1 FROM opening_balances WHERE account_code = ? LIMIT 1", code, code)
			if err != nil {
				return nil, err
			}
			if has != nil {
				return nil, apiErrStatus(409, "ACCOUNT_HAS_ACTIVITY", "科目已有凭证或期初余额，不能修改辅助核算配置")
			}
			if !boolInt(account["is_leaf"]) && len(newAux) > 0 {
				return nil, apiErr("AUX_NOT_ALLOWED", "非末级科目不能启用辅助核算")
			}
		}
	}
	err = beginTx(db, func(tx *sql.Tx) error {
		if _, err := tx.Exec("UPDATE accounts SET name = ?, aux_types = ?, is_active = ? WHERE code = ?", name, jsonText(newAux), active, code); err != nil {
			return err
		}
		return insertAudit(tx, "ACCOUNT_UPDATE", "account", code, nil, "system", payload)
	})
	if err != nil {
		return nil, err
	}
	return getAccount(db, code)
}

func createAuxItem(db *sql.DB, payload map[string]any) (map[string]any, error) {
	typ, code, name := toStr(payload["aux_type"]), toStr(payload["code"]), strings.TrimSpace(toStr(payload["name"]))
	if name == "" || code == "" {
		return nil, apiErr("VALIDATION_ERROR", "辅助核算编码和名称不能为空")
	}
	existing, err := queryOne(db, "SELECT 1 FROM aux_items WHERE aux_type = ? AND code = ?", typ, code)
	if err != nil {
		return nil, err
	}
	if existing != nil {
		return nil, apiErrStatus(409, "AUX_CODE_EXISTS", "同一辅助核算类型下编码已存在")
	}
	active := true
	if v, ok := payload["is_active"]; ok {
		active = truthy(v)
	}
	var id int64
	err = beginTx(db, func(tx *sql.Tx) error {
		res, err := tx.Exec("INSERT INTO aux_items(aux_type, code, name, is_active, created_at) VALUES (?, ?, ?, ?, ?)", typ, code, name, boolIntVal(active), nowUTC())
		if err != nil {
			return err
		}
		id, _ = res.LastInsertId()
		return insertAudit(tx, "AUX_CREATE", "aux_item", id, nil, "system", payload)
	})
	if err != nil {
		return nil, err
	}
	return getAuxItem(db, id)
}

func updateAuxItem(db *sql.DB, id int64, payload map[string]any) (map[string]any, error) {
	item, err := getAuxItem(db, id)
	if err != nil {
		return nil, err
	}
	name := toStr(item["name"])
	active := boolInt(item["is_active"])
	if v, ok := payload["name"]; ok && v != nil {
		name = toStr(v)
	}
	if v, ok := payload["is_active"]; ok && v != nil {
		active = truthy(v)
	}
	err = beginTx(db, func(tx *sql.Tx) error {
		if _, err := tx.Exec("UPDATE aux_items SET name = ?, is_active = ? WHERE id = ?", name, active, id); err != nil {
			return err
		}
		return insertAudit(tx, "AUX_UPDATE", "aux_item", id, nil, "system", payload)
	})
	if err != nil {
		return nil, err
	}
	return getAuxItem(db, id)
}

func insertVoucherTx(tx dbtx, payload map[string]any, source, actor string) (int64, error) {
	voucherDate := toStr(payload["voucher_date"])
	if err := validDate(voucherDate); err != nil {
		return 0, err
	}
	linesRaw, _ := payload["lines"].([]any)
	lines := normalizeLines(linesRaw)
	if err := validateVoucherLines(tx, lines); err != nil {
		return 0, err
	}
	period := voucherDate[:7]
	word := toStr(payload["voucher_word"])
	if word == "" {
		word = "记"
	}
	if !venueCodeOK(word) {
		return 0, apiErr("INVALID_VOUCHER_WORD", "凭证字只能为记、收、付、转")
	}
	if err := requireOpenPeriod(tx, period); err != nil {
		return 0, err
	}
	var number int64
	if payload["voucher_no"] == nil || toInt(payload["voucher_no"]) == 0 {
		row, err := queryOne(tx, "SELECT COALESCE(MAX(voucher_no), 0) + 1 AS next_no FROM vouchers WHERE period = ? AND voucher_word = ?", period, word)
		if err != nil {
			return 0, err
		}
		number = toInt(row["next_no"])
	} else {
		number = toInt(payload["voucher_no"])
		used, err := queryOne(tx, "SELECT id FROM vouchers WHERE period = ? AND voucher_word = ? AND voucher_no = ?", period, word, number)
		if err != nil {
			return 0, err
		}
		if used != nil {
			return 0, apiErrStatus(409, "VOUCHER_NO_EXISTS", "%s %s字第 %d 号已被占用", period, word, number)
		}
	}
	prepared := toStr(payload["prepared_by"])
	if prepared == "" {
		prepared = actor
	}
	now := nowUTC()
	if err := ensurePeriod(tx, period); err != nil {
		return 0, err
	}
	res, err := tx.Exec("INSERT INTO vouchers(period,voucher_word,voucher_no,voucher_date,status,source,prepared_by,created_at,updated_at) VALUES(?,?,?,?, 'DRAFT', ?,?,?,?)",
		period, word, number, voucherDate, source, prepared, now, now)
	if err != nil {
		return 0, err
	}
	id, _ := res.LastInsertId()
	for i, line := range lines {
		if _, err := tx.Exec("INSERT INTO voucher_lines(voucher_id,line_no,summary,account_code,aux_item_id,debit_cents,credit_cents,cash_flow_code) VALUES(?,?,?,?,?,?,?,?)",
			id, i+1, toStr(line["summary"]), toStr(line["account_code"]), line["aux_item_id"], toInt(line["debit_cents"]), toInt(line["credit_cents"]), emptyToNil(line["cash_flow_code"]),
		); err != nil {
			return 0, err
		}
	}
	if err := insertAudit(tx, "VOUCHER_CREATE", "voucher", id, period, prepared, map[string]any{"source": source, "number": number}); err != nil {
		return 0, err
	}
	return id, nil
}

func emptyToNil(v any) any {
	if v == nil {
		return nil
	}
	if s := toStr(v); s != "" {
		return s
	}
	return nil
}

func createVoucher(db *sql.DB, payload map[string]any, source, actor string) (map[string]any, error) {
	var id int64
	err := beginTx(db, func(tx *sql.Tx) error {
		var err error
		id, err = insertVoucherTx(tx, payload, source, actor)
		return err
	})
	if err != nil {
		return nil, err
	}
	return getVoucher(db, id)
}

func getVoucherSummary(q dbtx, id int64) (map[string]any, error) {
	row, err := queryOne(q, `
		SELECT v.*, COUNT(vl.id) AS line_count,
		       COALESCE(SUM(vl.debit_cents), 0) AS debit_total_cents,
		       COALESCE(SUM(vl.credit_cents), 0) AS credit_total_cents,
		       (SELECT vl2.summary FROM voucher_lines vl2 WHERE vl2.voucher_id = v.id ORDER BY vl2.line_no LIMIT 1) AS summary
		FROM vouchers v LEFT JOIN voucher_lines vl ON vl.voucher_id = v.id
		WHERE v.id = ? GROUP BY v.id`, id)
	if err != nil {
		return nil, err
	}
	if row == nil {
		return nil, apiErrStatus(404, "VOUCHER_NOT_FOUND", "凭证 %d 不存在", id)
	}
	summary := toStr(row["summary"])
	return map[string]any{
		"id": toInt(row["id"]), "period": toStr(row["period"]), "voucher_word": toStr(row["voucher_word"]), "voucher_no": toInt(row["voucher_no"]),
		"voucher_date": toStr(row["voucher_date"]), "status": toStr(row["status"]), "prepared_by": toStr(row["prepared_by"]),
		"audited_by": row["audited_by"], "audited_at": row["audited_at"], "posted_at": row["posted_at"],
		"attachment_cnt": toInt(row["attachment_cnt"]), "attachment_path": row["attachment_path"], "reversal_of_id": row["reversal_of_id"],
		"created_at": toStr(row["created_at"]), "updated_at": toStr(row["updated_at"]), "line_count": toInt(row["line_count"]),
		"debit_total_cents": toInt(row["debit_total_cents"]), "credit_total_cents": toInt(row["credit_total_cents"]), "summary": summary,
	}, nil
}

func getVoucher(q dbtx, id int64) (map[string]any, error) {
	summary, err := getVoucherSummary(q, id)
	if err != nil {
		return nil, err
	}
	lines, err := queryMaps(q, "SELECT id, voucher_id, line_no, summary, account_code, aux_item_id, debit_cents, credit_cents, cash_flow_code FROM voucher_lines WHERE voucher_id = ? ORDER BY line_no", id)
	if err != nil {
		return nil, err
	}
	if lines == nil {
		lines = []map[string]any{}
	}
	summary["lines"] = lines
	return summary, nil
}

func updateVoucher(db *sql.DB, id int64, payload map[string]any) (map[string]any, error) {
	existing, err := getVoucherSummary(db, id)
	if err != nil {
		return nil, err
	}
	if toStr(existing["status"]) != "DRAFT" {
		return nil, apiErrStatus(409, "VOUCHER_NOT_DRAFT", "仅草稿凭证允许修改")
	}
	if err := requireOpenPeriod(db, toStr(existing["period"])); err != nil {
		return nil, err
	}
	date := toStr(payload["voucher_date"])
	if err := validDate(date); err != nil {
		return nil, err
	}
	linesRaw, _ := payload["lines"].([]any)
	lines := normalizeLines(linesRaw)
	if err := validateVoucherLines(db, lines); err != nil {
		return nil, err
	}
	period := date[:7]
	if err := requireOpenPeriod(db, period); err != nil {
		return nil, err
	}
	word := toStr(payload["voucher_word"])
	if word == "" {
		word = "记"
	}
	if !venueCodeOK(word) {
		return nil, apiErr("INVALID_VOUCHER_WORD", "凭证字只能为记、收、付、转")
	}
	number := toInt(payload["voucher_no"])
	used, err := queryOne(db, "SELECT id FROM vouchers WHERE period = ? AND voucher_word = ? AND voucher_no = ? AND id <> ?", period, word, number, id)
	if err != nil {
		return nil, err
	}
	if used != nil {
		return nil, apiErrStatus(409, "VOUCHER_NO_EXISTS", "%s %s字第 %d 号已被占用", period, word, number)
	}
	now := nowUTC()
	err = beginTx(db, func(tx *sql.Tx) error {
		if err := ensurePeriod(tx, period); err != nil {
			return err
		}
		if _, err := tx.Exec("UPDATE vouchers SET period=?,voucher_word=?,voucher_no=?,voucher_date=?,prepared_by=?,updated_at=? WHERE id=?", period, word, number, date, toStr(payload["prepared_by"]), now, id); err != nil {
			return err
		}
		if _, err := tx.Exec("DELETE FROM voucher_lines WHERE voucher_id = ?", id); err != nil {
			return err
		}
		for i, line := range lines {
			if _, err := tx.Exec("INSERT INTO voucher_lines(voucher_id,line_no,summary,account_code,aux_item_id,debit_cents,credit_cents,cash_flow_code) VALUES(?,?,?,?,?,?,?,?)",
				id, i+1, toStr(line["summary"]), toStr(line["account_code"]), line["aux_item_id"], toInt(line["debit_cents"]), toInt(line["credit_cents"]), emptyToNil(line["cash_flow_code"])); err != nil {
				return err
			}
		}
		actor := toStr(payload["prepared_by"])
		if actor == "" {
			actor = "system"
		}
		return insertAudit(tx, "VOUCHER_UPDATE", "voucher", id, period, actor, nil)
	})
	if err != nil {
		return nil, err
	}
	return getVoucher(db, id)
}

func deleteVoucher(db *sql.DB, id int64, actor string) error {
	existing, err := getVoucherSummary(db, id)
	if err != nil {
		return err
	}
	if toStr(existing["status"]) != "DRAFT" {
		return apiErrStatus(409, "VOUCHER_NOT_DRAFT", "仅草稿凭证允许删除")
	}
	if err := requireOpenPeriod(db, toStr(existing["period"])); err != nil {
		return err
	}
	return beginTx(db, func(tx *sql.Tx) error {
		if _, err := tx.Exec("DELETE FROM vouchers WHERE id = ?", id); err != nil {
			return err
		}
		return insertAudit(tx, "VOUCHER_DELETE", "voucher", id, toStr(existing["period"]), actor, map[string]any{"voucher_no": toInt(existing["voucher_no"])})
	})
}

func listVouchers(db *sql.DB, period, status, word, keyword string, page, pageSize int) (map[string]any, error) {
	where := "1=1"
	var args []any
	if period != "" {
		if err := requirePeriod(period); err != nil {
			return nil, err
		}
		where += " AND v.period = ?"
		args = append(args, period)
	}
	if status != "" {
		where += " AND v.status = ?"
		args = append(args, status)
	}
	if word != "" {
		where += " AND v.voucher_word = ?"
		args = append(args, word)
	}
	if keyword != "" {
		where += " AND (v.prepared_by LIKE ? OR EXISTS (SELECT 1 FROM voucher_lines vl WHERE vl.voucher_id = v.id AND vl.summary LIKE ?))"
		like := "%" + keyword + "%"
		args = append(args, like, like)
	}
	totalRow, err := queryOne(db, "SELECT COUNT(*) AS c FROM vouchers v WHERE "+where, args...)
	if err != nil {
		return nil, err
	}
	total := toInt(totalRow["c"])
	offset := (page - 1) * pageSize
	idRows, err := queryMaps(db, "SELECT v.id FROM vouchers v WHERE "+where+" ORDER BY v.voucher_date DESC, v.voucher_no DESC, v.id DESC LIMIT ? OFFSET ?", append(args, pageSize, offset)...)
	if err != nil {
		return nil, err
	}
	items := make([]map[string]any, 0, len(idRows))
	for _, r := range idRows {
		item, err := getVoucherSummary(db, toInt(r["id"]))
		if err != nil {
			return nil, err
		}
		items = append(items, item)
	}
	return map[string]any{"items": items, "total": total, "page": page, "page_size": pageSize}, nil
}

func getVoucherRow(q dbtx, id int64) (map[string]any, error) {
	row, err := queryOne(q, "SELECT * FROM vouchers WHERE id = ?", id)
	if err != nil {
		return nil, err
	}
	if row == nil {
		return nil, apiErrStatus(404, "VOUCHER_NOT_FOUND", "凭证 %d 不存在", id)
	}
	return row, nil
}

func auditVoucher(db *sql.DB, id int64, actor string) (map[string]any, error) {
	v, err := getVoucherRow(db, id)
	if err != nil {
		return nil, err
	}
	if toStr(v["status"]) != "DRAFT" {
		return nil, apiErrStatus(409, "VOUCHER_NOT_DRAFT", "只有草稿凭证可以审核")
	}
	if err := requireOpenPeriod(db, toStr(v["period"])); err != nil {
		return nil, err
	}
	// Opening trial balance check by fiscal year.
	year := int(voucherYear(v))
	trial, err := openingTrialSummary(db, year)
	if err != nil {
		return nil, err
	}
	if !truthy(trial["balanced"]) {
		return nil, apiErr("OPENING_UNBALANCED", "年度期初余额试算不平衡，不能审核凭证")
	}
	now := nowUTC()
	if err := beginTx(db, func(tx *sql.Tx) error {
		if _, err := tx.Exec("UPDATE vouchers SET status='AUDITED', audited_by=?, audited_at=?, updated_at=? WHERE id=?", actor, now, now, id); err != nil {
			return err
		}
		return insertAudit(tx, "VOUCHER_AUDIT", "voucher", id, toStr(v["period"]), actor, nil)
	}); err != nil {
		return nil, err
	}
	return getVoucher(db, id)
}

func voucherYear(v map[string]any) int64 {
	return toInt(toStr(v["voucher_date"])[:4])
}

func unauditVoucher(db *sql.DB, id int64, actor string) (map[string]any, error) {
	v, err := getVoucherRow(db, id)
	if err != nil {
		return nil, err
	}
	if toStr(v["status"]) != "AUDITED" {
		return nil, apiErrStatus(409, "VOUCHER_NOT_AUDITED", "只有已审核凭证可以反审核")
	}
	if err := requireOpenPeriod(db, toStr(v["period"])); err != nil {
		return nil, err
	}
	now := nowUTC()
	if err := beginTx(db, func(tx *sql.Tx) error {
		if _, err := tx.Exec("UPDATE vouchers SET status='DRAFT', audited_by=NULL, audited_at=NULL, updated_at=? WHERE id=?", now, id); err != nil {
			return err
		}
		return insertAudit(tx, "VOUCHER_UNAUDIT", "voucher", id, toStr(v["period"]), actor, nil)
	}); err != nil {
		return nil, err
	}
	return getVoucher(db, id)
}

func postVoucher(db *sql.DB, id int64, actor string) (map[string]any, error) {
	v, err := getVoucherRow(db, id)
	if err != nil {
		return nil, err
	}
	if toStr(v["status"]) != "AUDITED" {
		return nil, apiErrStatus(409, "VOUCHER_NOT_AUDITED", "只有已审核凭证可以过账")
	}
	if err := requireOpenPeriod(db, toStr(v["period"])); err != nil {
		return nil, err
	}
	trial, err := openingTrialSummary(db, int(voucherYear(v)))
	if err != nil {
		return nil, err
	}
	if !truthy(trial["balanced"]) {
		return nil, apiErr("OPENING_UNBALANCED", "年度期初余额试算不平衡，不能过账凭证")
	}
	now := nowUTC()
	if err := beginTx(db, func(tx *sql.Tx) error {
		if _, err := tx.Exec("UPDATE vouchers SET status='POSTED', posted_at=?, updated_at=? WHERE id=?", now, now, id); err != nil {
			return err
		}
		return insertAudit(tx, "VOUCHER_POST", "voucher", id, toStr(v["period"]), actor, nil)
	}); err != nil {
		return nil, err
	}
	return getVoucher(db, id)
}

func reverseVoucher(db *sql.DB, id int64, payload map[string]any) (map[string]any, error) {
	original, err := getVoucherRow(db, id)
	if err != nil {
		return nil, err
	}
	if toStr(original["status"]) != "POSTED" {
		return nil, apiErrStatus(409, "VOUCHER_NOT_POSTED", "只有已过账凭证可以红字冲销")
	}
	existing, err := queryOne(db, "SELECT 1 FROM vouchers WHERE reversal_of_id = ?", id)
	if err != nil {
		return nil, err
	}
	if existing != nil {
		return nil, apiErrStatus(409, "ALREADY_REVERSED", "该凭证已经红字冲销过")
	}
	originalLines, err := queryMaps(db, "SELECT * FROM voucher_lines WHERE voucher_id = ? ORDER BY line_no", id)
	if err != nil {
		return nil, err
	}
	newDate := toStr(payload["voucher_date"])
	if newDate == "" {
		newDate = toStr(original["voucher_date"])
	}
	if err := validDate(newDate); err != nil {
		return nil, err
	}
	newPeriod := newDate[:7]
	if err := requireOpenPeriod(db, newPeriod); err != nil {
		return nil, err
	}
	word := toStr(payload["voucher_word"])
	if word == "" {
		word = toStr(original["voucher_word"])
	}
	if !venueCodeOK(word) {
		return nil, apiErr("INVALID_VOUCHER_WORD", "凭证字只能为记、收、付、转")
	}
	actor := toStr(payload["actor"])
	summaryOverride := toStr(payload["summary"])
	lines := make([]map[string]any, 0, len(originalLines))
	for _, l := range originalLines {
		summary := summaryOverride
		if summary == "" {
			summary = "红字冲销：" + toStr(l["summary"])
		}
		lines = append(lines, map[string]any{"summary": summary, "account_code": toStr(l["account_code"]), "aux_item_id": l["aux_item_id"], "debit_cents": toInt(l["credit_cents"]), "credit_cents": toInt(l["debit_cents"]), "cash_flow_code": l["cash_flow_code"]})
	}
	if err := validateVoucherLines(db, lines); err != nil {
		return nil, err
	}
	row, err := queryOne(db, "SELECT COALESCE(MAX(voucher_no), 0) + 1 AS next_no FROM vouchers WHERE period = ? AND voucher_word = ?", newPeriod, word)
	if err != nil {
		return nil, err
	}
	number := toInt(row["next_no"])
	now := nowUTC()
	var newID int64
	err = beginTx(db, func(tx *sql.Tx) error {
		if err := ensurePeriod(tx, newPeriod); err != nil {
			return err
		}
		res, err := tx.Exec("INSERT INTO vouchers(period,voucher_word,voucher_no,voucher_date,status,source,prepared_by,reversal_of_id,created_at,updated_at) VALUES(?,?,?,?, 'DRAFT','REVERSAL',?,?,?,?)", newPeriod, word, number, newDate, actor, id, now, now)
		if err != nil {
			return err
		}
		newID, _ = res.LastInsertId()
		for i, line := range lines {
			if _, err := tx.Exec("INSERT INTO voucher_lines(voucher_id,line_no,summary,account_code,aux_item_id,debit_cents,credit_cents,cash_flow_code) VALUES(?,?,?,?,?,?,?,?)", newID, i+1, toStr(line["summary"]), toStr(line["account_code"]), line["aux_item_id"], toInt(line["debit_cents"]), toInt(line["credit_cents"]), emptyToNil(line["cash_flow_code"])); err != nil {
				return err
			}
		}
		return insertAudit(tx, "VOUCHER_REVERSE", "voucher", id, newPeriod, actor, map[string]any{"reversal_voucher_id": newID})
	})
	if err != nil {
		return nil, err
	}
	return getVoucher(db, newID)
}

func templateResponse(q dbtx, id int64) (map[string]any, error) {
	row, err := queryOne(q, "SELECT * FROM voucher_templates WHERE id = ?", id)
	if err != nil {
		return nil, err
	}
	if row == nil {
		return nil, apiErrStatus(404, "TEMPLATE_NOT_FOUND", "常用凭证模板 %d 不存在", id)
	}
	row["is_active"] = boolInt(row["is_active"])
	lines, err := queryMaps(q, "SELECT id,line_no,summary,account_code,aux_item_id,debit_cents,credit_cents,cash_flow_code FROM voucher_template_lines WHERE template_id = ? ORDER BY line_no", id)
	if err != nil {
		return nil, err
	}
	if lines == nil {
		lines = []map[string]any{}
	}
	row["lines"] = lines
	return row, nil
}

func listTemplates(q dbtx) ([]map[string]any, error) {
	ids, err := queryMaps(q, "SELECT id FROM voucher_templates ORDER BY id")
	if err != nil {
		return nil, err
	}
	out := make([]map[string]any, 0, len(ids))
	for _, r := range ids {
		t, err := templateResponse(q, toInt(r["id"]))
		if err != nil {
			return nil, err
		}
		out = append(out, t)
	}
	return out, nil
}

func createTemplate(db *sql.DB, payload map[string]any) (map[string]any, error) {
	rawLines, _ := payload["lines"].([]any)
	lines := normalizeLines(rawLines)
	if err := validateVoucherLines(db, lines); err != nil {
		return nil, err
	}
	name := strings.TrimSpace(toStr(payload["name"]))
	if name == "" {
		return nil, apiErr("VALIDATION_ERROR", "模板名称不能为空")
	}
	existing, err := queryOne(db, "SELECT 1 FROM voucher_templates WHERE name = ?", name)
	if err != nil {
		return nil, err
	}
	if existing != nil {
		return nil, apiErrStatus(409, "TEMPLATE_NAME_EXISTS", "常用凭证模板名称已存在")
	}
	now := nowUTC()
	var id int64
	err = beginTx(db, func(tx *sql.Tx) error {
		res, err := tx.Exec("INSERT INTO voucher_templates(name,description,is_active,created_at,updated_at) VALUES(?,?,?,?,?)", name, toStr(payload["description"]), boolIntVal(truthy(payload["is_active"])), now, now)
		if err != nil {
			return err
		}
		id, _ = res.LastInsertId()
		for i, l := range lines {
			if _, err := tx.Exec("INSERT INTO voucher_template_lines(template_id,line_no,summary,account_code,aux_item_id,debit_cents,credit_cents,cash_flow_code) VALUES(?,?,?,?,?,?,?,?)", id, i+1, toStr(l["summary"]), toStr(l["account_code"]), l["aux_item_id"], toInt(l["debit_cents"]), toInt(l["credit_cents"]), emptyToNil(l["cash_flow_code"])); err != nil {
				return err
			}
		}
		return insertAudit(tx, "TEMPLATE_CREATE", "voucher_template", id, nil, "system", nil)
	})
	if err != nil {
		return nil, err
	}
	return templateResponse(db, id)
}

func updateTemplate(db *sql.DB, id int64, payload map[string]any) (map[string]any, error) {
	if _, err := templateResponse(db, id); err != nil {
		return nil, err
	}
	rawLines, _ := payload["lines"].([]any)
	lines := normalizeLines(rawLines)
	if err := validateVoucherLines(db, lines); err != nil {
		return nil, err
	}
	name := strings.TrimSpace(toStr(payload["name"]))
	existing, err := queryOne(db, "SELECT 1 FROM voucher_templates WHERE name = ? AND id <> ?", name, id)
	if err != nil {
		return nil, err
	}
	if existing != nil {
		return nil, apiErrStatus(409, "TEMPLATE_NAME_EXISTS", "常用凭证模板名称已存在")
	}
	err = beginTx(db, func(tx *sql.Tx) error {
		if _, err := tx.Exec("UPDATE voucher_templates SET name=?,description=?,is_active=?,updated_at=? WHERE id=?", name, toStr(payload["description"]), boolIntVal(truthy(payload["is_active"])), nowUTC(), id); err != nil {
			return err
		}
		if _, err := tx.Exec("DELETE FROM voucher_template_lines WHERE template_id = ?", id); err != nil {
			return err
		}
		for i, l := range lines {
			if _, err := tx.Exec("INSERT INTO voucher_template_lines(template_id,line_no,summary,account_code,aux_item_id,debit_cents,credit_cents,cash_flow_code) VALUES(?,?,?,?,?,?,?,?)", id, i+1, toStr(l["summary"]), toStr(l["account_code"]), l["aux_item_id"], toInt(l["debit_cents"]), toInt(l["credit_cents"]), emptyToNil(l["cash_flow_code"])); err != nil {
				return err
			}
		}
		return insertAudit(tx, "TEMPLATE_UPDATE", "voucher_template", id, nil, "system", nil)
	})
	if err != nil {
		return nil, err
	}
	return templateResponse(db, id)
}

func deleteTemplate(db *sql.DB, id int64) error {
	if _, err := templateResponse(db, id); err != nil {
		return err
	}
	return beginTx(db, func(tx *sql.Tx) error {
		if _, err := tx.Exec("DELETE FROM voucher_templates WHERE id = ?", id); err != nil {
			return err
		}
		return insertAudit(tx, "TEMPLATE_DELETE", "voucher_template", id, nil, "system", nil)
	})
}

func reverseKey(m map[string]any, key string) any {
	if v, ok := m[key]; ok {
		return v
	}
	return nil
}

// compile-time guards for imports that are intentionally kept near the code.
var _ = errors.Is
var _ = sort.Strings
