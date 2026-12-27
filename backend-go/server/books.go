package main

import (
	"database/sql"
	"encoding/json"
	"fmt"
	"io/fs"
	"sort"
	"strings"

	"github.com/xuri/excelize/v2"
)

type balanceKey struct {
	code string
	aux  int64
}

func previousPeriod(period string) string {
	serial := int(toInt(period[:4]))*12 + int(toInt(period[5:7])) - 1
	serial--
	if serial <= 0 {
		return "0000-01"
	}
	return fmt.Sprintf("%04d-%02d", serial/12, serial%12+1)
}

func annualOpeningByKey(q dbtx, fiscalYear int) (map[balanceKey]int64, error) {
	rows, err := queryMaps(q, `SELECT ob.account_code, ob.aux_item_id, ob.opening_cents, a.direction
		FROM opening_balances ob JOIN accounts a ON a.code = ob.account_code WHERE ob.fiscal_year = ?`, fiscalYear)
	if err != nil {
		return nil, err
	}
	out := map[balanceKey]int64{}
	for _, r := range rows {
		out[balanceKey{toStr(r["account_code"]), toInt(r["aux_item_id"])}] = toInt(r["opening_cents"]) * toInt(r["direction"])
	}
	return out, nil
}

func movementByKey(q dbtx, start, end string, excludeCarry bool, auxType, accountCode string) (map[balanceKey]int64, error) {
	if start > end {
		return map[balanceKey]int64{}, nil
	}
	sqlText := `SELECT vl.account_code, COALESCE(vl.aux_item_id, 0) AS aux_item_id,
		SUM(vl.debit_cents - vl.credit_cents) AS raw
		FROM voucher_lines vl JOIN vouchers v ON v.id = vl.voucher_id JOIN accounts a ON a.code = vl.account_code
		WHERE v.status = 'POSTED' AND v.period >= ? AND v.period <= ?`
	args := []any{start, end}
	if excludeCarry {
		sqlText += " AND NOT (a.category = 'PROFIT_LOSS' AND v.source = 'PROFIT_CARRY_FORWARD')"
	}
	if auxType != "" {
		sqlText += " AND vl.aux_item_id IN (SELECT id FROM aux_items WHERE aux_type = ?)"
		args = append(args, auxType)
	}
	if accountCode != "" {
		sqlText += " AND vl.account_code = ?"
		args = append(args, accountCode)
	}
	sqlText += " GROUP BY vl.account_code, COALESCE(vl.aux_item_id, 0)"
	rows, err := queryMaps(q, sqlText, args...)
	if err != nil {
		return nil, err
	}
	out := map[balanceKey]int64{}
	for _, r := range rows {
		out[balanceKey{toStr(r["account_code"]), toInt(r["aux_item_id"])}] = toInt(r["raw"])
	}
	return out, nil
}

func openingAndPeriodRaw(q dbtx, period string) (map[balanceKey]int64, map[balanceKey]int64, error) {
	fy := int(toInt(period[:4]))
	fyStart := fmt.Sprintf("%04d-01", fy)
	opening, err := annualOpeningByKey(q, fy)
	if err != nil {
		return nil, nil, err
	}
	priorEnd := previousPeriod(period)
	if priorEnd >= fyStart {
		prior, err := movementByKey(q, fyStart, priorEnd, false, "", "")
		if err != nil {
			return nil, nil, err
		}
		for k, v := range prior {
			opening[k] += v
		}
	}
	periodMap, err := movementByKey(q, period, period, false, "", "")
	if err != nil {
		return nil, nil, err
	}
	return opening, periodMap, nil
}

func combinedByAccount(opening, period map[balanceKey]int64) (map[string]int64, map[string]int64) {
	o, m := map[string]int64{}, map[string]int64{}
	for k, v := range opening {
		o[k.code] += v
	}
	for k, v := range period {
		m[k.code] += v
	}
	return o, m
}

func paged(items []map[string]any, page, pageSize int) map[string]any {
	total := len(items)
	start := (page - 1) * pageSize
	if start > total {
		start = total
	}
	end := start + pageSize
	if end > total {
		end = total
	}
	return map[string]any{"items": items[start:end], "total": total, "page": page, "page_size": pageSize}
}

func accountBalances(q dbtx, period string, includeZero bool, page, pageSize int) (map[string]any, error) {
	if err := requirePeriod(period); err != nil {
		return nil, err
	}
	infos, err := accountInfos(q)
	if err != nil {
		return nil, err
	}
	openMap, periodMap, err := openingAndPeriodRaw(q, period)
	if err != nil {
		return nil, err
	}
	opening, movement := combinedByAccount(openMap, periodMap)
	var result []map[string]any
	for _, a := range infos {
		if !a.IsLeaf {
			continue
		}
		openRaw := opening[a.Code]
		periodRaw := movement[a.Code]
		closeRaw := openRaw + periodRaw
		if !includeZero && openRaw == 0 && periodRaw == 0 {
			continue
		}
		od, oc := splitRaw(openRaw)
		pd, pc := splitRaw(periodRaw)
		cd, cc := splitRaw(closeRaw)
		result = append(result, map[string]any{
			"account_code": a.Code, "account_name": a.Name, "category": a.Category, "direction": a.Direction,
			"opening_debit_cents": od, "opening_credit_cents": oc, "period_debit_cents": pd, "period_credit_cents": pc,
			"closing_debit_cents": cd, "closing_credit_cents": cc,
		})
	}
	if result == nil {
		result = []map[string]any{}
	}
	return paged(result, page, pageSize), nil
}

func periodRange(from, to string) ([]string, error) {
	if err := requirePeriod(from); err != nil {
		return nil, err
	}
	if err := requirePeriod(to); err != nil {
		return nil, err
	}
	start := int(toInt(from[:4]))*12 + int(toInt(from[5:7])) - 1
	end := int(toInt(to[:4]))*12 + int(toInt(to[5:7])) - 1
	if end < start {
		return nil, apiErr("INVALID_PERIOD_RANGE", "结束期间不能早于开始期间")
	}
	if end-start > 12 {
		return nil, apiErr("PERIOD_RANGE_TOO_LARGE", "总账查询期间范围最多 12 个月")
	}
	var result []string
	for s := start; s <= end; s++ {
		result = append(result, fmt.Sprintf("%04d-%02d", s/12, s%12+1))
	}
	return result, nil
}

func generalLedger(q dbtx, accountCode, from, to string) (map[string]any, error) {
	infos, err := accountInfos(q)
	if err != nil {
		return nil, err
	}
	byCode, leafMap := accountTree(infos)
	account, ok := byCode[accountCode]
	if !ok {
		return nil, apiErrStatus(404, "ACCOUNT_NOT_FOUND", "科目 %s 不存在", accountCode)
	}
	leaves := map[string]bool{}
	for _, c := range leafMap[accountCode] {
		leaves[c] = true
	}
	months, err := periodRange(from, to)
	if err != nil {
		return nil, err
	}
	var items []map[string]any
	for _, month := range months {
		openMap, moveMap, err := openingAndPeriodRaw(q, month)
		_ = moveMap
		if err != nil {
			return nil, err
		}
		var openRaw, periodRaw int64
		for k, v := range openMap {
			if leaves[k.code] {
				openRaw += v
			}
		}
		for k, v := range moveMap {
			if leaves[k.code] {
				periodRaw += v
			}
		}
		closeRaw := openRaw + periodRaw
		od, oc := splitRaw(openRaw)
		pd, pc := splitRaw(periodRaw)
		cd, cc := splitRaw(closeRaw)
		items = append(items, map[string]any{"period": month, "opening_debit_cents": od, "opening_credit_cents": oc, "period_debit_cents": pd, "period_credit_cents": pc, "closing_debit_cents": cd, "closing_credit_cents": cc})
	}
	return map[string]any{"account_code": account.Code, "account_name": account.Name, "direction": account.Direction, "items": items}, nil
}

const entrySelect = `SELECT v.id AS voucher_id, v.voucher_date, v.period, v.voucher_word, v.voucher_no,
	vl.line_no, vl.summary, vl.account_code, a.name AS account_name,
	vl.aux_item_id, ai.name AS aux_item_name, vl.cash_flow_code, vl.debit_cents, vl.credit_cents
	FROM voucher_lines vl JOIN vouchers v ON v.id = vl.voucher_id
	JOIN accounts a ON a.code = vl.account_code LEFT JOIN aux_items ai ON ai.id = vl.aux_item_id `

func ledgerEntry(row map[string]any, running any) map[string]any {
	return map[string]any{
		"voucher_id": toInt(row["voucher_id"]), "voucher_date": toStr(row["voucher_date"]), "period": toStr(row["period"]),
		"voucher_word": toStr(row["voucher_word"]), "voucher_no": toInt(row["voucher_no"]), "line_no": toInt(row["line_no"]),
		"summary": toStr(row["summary"]), "account_code": toStr(row["account_code"]), "account_name": toStr(row["account_name"]),
		"aux_item_id": row["aux_item_id"], "aux_item_name": row["aux_item_name"], "cash_flow_code": row["cash_flow_code"],
		"debit_cents": toInt(row["debit_cents"]), "credit_cents": toInt(row["credit_cents"]), "running_balance_cents": running,
	}
}

func detailLedger(q dbtx, accountCode, period string, auxItemID any, page, pageSize int) (map[string]any, error) {
	if err := requirePeriod(period); err != nil {
		return nil, err
	}
	infos, err := accountInfos(q)
	if err != nil {
		return nil, err
	}
	byCode, leafMap := accountTree(infos)
	account, ok := byCode[accountCode]
	if !ok {
		return nil, apiErrStatus(404, "ACCOUNT_NOT_FOUND", "科目 %s 不存在", accountCode)
	}
	leaves := leafMap[accountCode]
	leafSet := map[string]bool{}
	for _, c := range leaves {
		leafSet[c] = true
	}
	openMap, _, err := openingAndPeriodRaw(q, period)
	if err != nil {
		return nil, err
	}
	auxFilter := int64(0)
	if auxItemID != nil {
		auxFilter = toInt(auxItemID)
	}
	var openingRaw int64
	for k, v := range openMap {
		if leafSet[k.code] && (auxFilter == 0 || k.aux == auxFilter) {
			openingRaw += v
		}
	}
	var entries []map[string]any
	if len(leaves) > 0 {
		placeholders := strings.TrimRight(strings.Repeat("?,", len(leaves)), ",")
		args := []any{period}
		sortedLeaves := append([]string(nil), leaves...)
		sort.Strings(sortedLeaves)
		for _, c := range sortedLeaves {
			args = append(args, c)
		}
		sqlText := entrySelect + " WHERE v.status = 'POSTED' AND v.period = ? AND vl.account_code IN (" + placeholders + ")"
		if auxFilter != 0 {
			sqlText += " AND vl.aux_item_id = ?"
			args = append(args, auxFilter)
		}
		sqlText += " ORDER BY v.voucher_date, v.voucher_word, v.voucher_no, vl.line_no, vl.id"
		entries, err = queryMaps(q, sqlText, args...)
		if err != nil {
			return nil, err
		}
	}
	var periodDebit, periodCredit, delta int64
	for _, e := range entries {
		periodDebit += toInt(e["debit_cents"])
		periodCredit += toInt(e["credit_cents"])
		delta += toInt(e["debit_cents"]) - toInt(e["credit_cents"])
	}
	total := len(entries)
	start := (page - 1) * pageSize
	if start > total {
		start = total
	}
	end := start + pageSize
	if end > total {
		end = total
	}
	running := openingRaw
	for _, e := range entries[:start] {
		running += toInt(e["debit_cents"]) - toInt(e["credit_cents"])
	}
	items := make([]map[string]any, 0, end-start)
	for _, e := range entries[start:end] {
		running += toInt(e["debit_cents"]) - toInt(e["credit_cents"])
		items = append(items, ledgerEntry(e, running*int64(account.Direction)))
	}
	closingRaw := openingRaw + delta
	var auxItem any
	if auxFilter != 0 {
		auxRow, err := getAuxItem(q, auxFilter)
		if err != nil {
			return nil, err
		}
		auxItem = auxRow
	}
	openingSide := "DEBIT"
	if openingRaw < 0 {
		openingSide = "CREDIT"
	}
	closingSide := "DEBIT"
	if closingRaw < 0 {
		closingSide = "CREDIT"
	}
	return map[string]any{
		"account_code": account.Code, "account_name": account.Name, "direction": account.Direction, "period": period,
		"opening_balance_cents": abs64(openingRaw), "opening_balance_side": openingSide,
		"period_debit_cents": periodDebit, "period_credit_cents": periodCredit,
		"closing_balance_cents": abs64(closingRaw), "closing_balance_side": closingSide,
		"aux_item": auxItem, "entries": map[string]any{"items": items, "total": total, "page": page, "page_size": pageSize},
	}, nil
}

func abs64(v int64) int64 {
	if v < 0 {
		return -v
	}
	return v
}

func journal(q dbtx, period string, page, pageSize int) (map[string]any, error) {
	if err := requirePeriod(period); err != nil {
		return nil, err
	}
	rows, err := queryMaps(q, entrySelect+" WHERE v.status = 'POSTED' AND v.period = ? ORDER BY v.voucher_date, v.voucher_word, v.voucher_no, vl.line_no, vl.id", period)
	if err != nil {
		return nil, err
	}
	items := make([]map[string]any, 0, len(rows))
	for _, r := range rows {
		items = append(items, ledgerEntry(r, nil))
	}
	return paged(items, page, pageSize), nil
}

func auxBalances(q dbtx, period, auxType, accountCode string, includeZero bool, page, pageSize int) (map[string]any, error) {
	if err := requirePeriod(period); err != nil {
		return nil, err
	}
	infos, err := accountInfos(q)
	if err != nil {
		return nil, err
	}
	byCode, leafMap := accountTree(infos)
	allowed := map[string]bool{}
	if accountCode != "" {
		for _, c := range leafMap[accountCode] {
			allowed[c] = true
		}
	}
	openMap, periodMap, err := openingAndPeriodRaw(q, period)
	if err != nil {
		return nil, err
	}
	auxMap, err := auxItemMap(q)
	if err != nil {
		return nil, err
	}
	keys := map[balanceKey]bool{}
	for k := range openMap {
		keys[k] = true
	}
	for k := range periodMap {
		keys[k] = true
	}
	sortedKeys := make([]balanceKey, 0, len(keys))
	for k := range keys {
		sortedKeys = append(sortedKeys, k)
	}
	sort.Slice(sortedKeys, func(i, j int) bool {
		if sortedKeys[i].code != sortedKeys[j].code {
			return sortedKeys[i].code < sortedKeys[j].code
		}
		return sortedKeys[i].aux < sortedKeys[j].aux
	})
	var items []map[string]any
	for _, k := range sortedKeys {
		if k.aux == 0 {
			continue
		}
		account, ok := byCode[k.code]
		aux := auxMap[k.aux]
		if !ok || aux == nil {
			continue
		}
		if auxType != "" && toStr(aux["aux_type"]) != auxType {
			continue
		}
		if accountCode != "" && !allowed[k.code] {
			continue
		}
		openRaw, periodRaw := openMap[k], periodMap[k]
		if !includeZero && openRaw == 0 && periodRaw == 0 {
			continue
		}
		closeRaw := openRaw + periodRaw
		od, oc := splitRaw(openRaw)
		pd, pc := splitRaw(periodRaw)
		cd, cc := splitRaw(closeRaw)
		items = append(items, map[string]any{
			"account_code": k.code, "account_name": account.Name, "category": account.Category, "direction": account.Direction,
			"opening_debit_cents": od, "opening_credit_cents": oc, "period_debit_cents": pd, "period_credit_cents": pc,
			"closing_debit_cents": cd, "closing_credit_cents": cc, "aux_type": toStr(aux["aux_type"]),
			"aux_item_id": k.aux, "aux_item_code": toStr(aux["code"]), "aux_item_name": toStr(aux["name"]),
		})
	}
	if items == nil {
		items = []map[string]any{}
	}
	return paged(items, page, pageSize), nil
}

type reportContext struct {
	q        dbtx
	period   string
	fy       int
	fyStart  string
	accounts map[string]AccountInfo
	leafMap  map[string][]string
	cash     map[string]bool
	cache    map[string]map[balanceKey]int64
}

func newReportContext(q dbtx, period string) (*reportContext, error) {
	infos, err := accountInfos(q)
	if err != nil {
		return nil, err
	}
	byCode, leafMap := accountTree(infos)
	fy := int(toInt(period[:4]))
	return &reportContext{q: q, period: period, fy: fy, fyStart: fmt.Sprintf("%04d-01", fy), accounts: byCode, leafMap: leafMap, cash: cashLeafCodes(infos), cache: map[string]map[balanceKey]int64{}}, nil
}

func (c *reportContext) movement(start, end string, exclude bool) (map[balanceKey]int64, error) {
	key := fmt.Sprintf("%s|%s|%v", start, end, exclude)
	if m, ok := c.cache[key]; ok {
		return m, nil
	}
	m, err := movementByKey(c.q, start, end, exclude, "", "")
	if err != nil {
		return nil, err
	}
	c.cache[key] = m
	return m, nil
}

func (c *reportContext) opening() (map[balanceKey]int64, error) {
	return annualOpeningByKey(c.q, c.fy)
}

func (c *reportContext) acct(reportID, column, code string) (int64, error) {
	account, ok := c.accounts[code]
	if !ok {
		return 0, nil
	}
	leaves := map[string]bool{}
	for _, l := range c.leafMap[code] {
		leaves[l] = true
	}
	var rawMap map[balanceKey]int64
	var err error
	if reportID == "balance_sheet" {
		rawMap, err = c.opening()
		if err != nil {
			return 0, err
		}
		if column != "opening" {
			copyMap := map[balanceKey]int64{}
			for k, v := range rawMap {
				copyMap[k] = v
			}
			mov, err := c.movement(c.fyStart, c.period, false)
			if err != nil {
				return 0, err
			}
			for k, v := range mov {
				copyMap[k] += v
			}
			rawMap = copyMap
		}
	} else {
		start := c.fyStart
		if column != "ytd" {
			start = c.period
		}
		rawMap, err = c.movement(start, c.period, reportID == "income_statement")
		if err != nil {
			return 0, err
		}
	}
	var raw int64
	for k, v := range rawMap {
		if leaves[k.code] {
			raw += v
		}
	}
	return raw * int64(account.Direction), nil
}

func (c *reportContext) side(column, code, side string) (int64, error) {
	account, ok := c.accounts[code]
	if !ok {
		return 0, nil
	}
	leaves := map[string]bool{}
	for _, l := range c.leafMap[code] {
		leaves[l] = true
	}
	rawMap, err := c.opening()
	if err != nil {
		return 0, err
	}
	if column != "opening" {
		copyMap := map[balanceKey]int64{}
		for k, v := range rawMap {
			copyMap[k] = v
		}
		mov, err := c.movement(c.fyStart, c.period, false)
		if err != nil {
			return 0, err
		}
		for k, v := range mov {
			copyMap[k] += v
		}
		rawMap = copyMap
	}
	var total int64
	for k, raw := range rawMap {
		if !leaves[k.code] {
			continue
		}
		if side == "debit" && raw > 0 {
			total += raw
		} else if side == "credit" && raw < 0 {
			total += -raw
		}
	}
	_ = account
	return total, nil
}

func (c *reportContext) cf(column, code string) (int64, error) {
	if len(c.cash) == 0 {
		return 0, nil
	}
	start := c.fyStart
	if column != "ytd" {
		start = c.period
	}
	leaves := make([]string, 0, len(c.cash))
	for code := range c.cash {
		leaves = append(leaves, code)
	}
	sort.Strings(leaves)
	args := []any{start, c.period, code}
	for _, l := range leaves {
		args = append(args, l)
	}
	placeholders := strings.TrimRight(strings.Repeat("?,", len(leaves)), ",")
	row, err := queryOne(c.q, `SELECT COALESCE(SUM(vl.debit_cents - vl.credit_cents), 0) AS raw
		FROM voucher_lines vl JOIN vouchers v ON v.id = vl.voucher_id
		WHERE v.status = 'POSTED' AND v.period >= ? AND v.period <= ? AND vl.cash_flow_code = ? AND vl.account_code IN (`+placeholders+`)`, args...)
	if err != nil {
		return 0, err
	}
	return toInt(row["raw"]), nil
}

func (c *reportContext) pnlProfit(column string) (int64, error) {
	if column != "closing" {
		return 0, nil
	}
	pnlLeaves := map[string]bool{}
	for code, account := range c.accounts {
		if account.Category == "PROFIT_LOSS" {
			for _, l := range c.leafMap[code] {
				pnlLeaves[l] = true
			}
		}
	}
	mov, err := c.movement(c.fyStart, c.period, false)
	if err != nil {
		return 0, err
	}
	var raw int64
	for k, v := range mov {
		if pnlLeaves[k.code] {
			raw += v
		}
	}
	return -raw, nil
}

func (c *reportContext) cashBalance(column string, openingSide bool) (int64, error) {
	openByKey, err := annualOpeningByKey(c.q, c.fy)
	if err != nil {
		return 0, err
	}
	var cashOpening int64
	for k, v := range openByKey {
		if c.cash[k.code] {
			cashOpening += v
		}
	}
	if openingSide && column == "ytd" {
		return cashOpening, nil
	}
	start := c.period
	end := c.period
	if openingSide {
		end = previousPeriod(c.period)
	}
	if column == "ytd" {
		start = c.fyStart
	}
	var movement int64
	if start <= end {
		mov, err := c.movement(start, end, false)
		if err != nil {
			return 0, err
		}
		for k, v := range mov {
			if c.cash[k.code] {
				movement += v
			}
		}
	}
	return cashOpening + movement, nil
}

type formulaReport struct {
	ID       string `json:"id"`
	Title    string `json:"title"`
	FormCode string `json:"form_code"`
	Columns  []struct {
		Key     string `json:"key"`
		Heading string `json:"heading"`
	} `json:"columns"`
	Rows []struct {
		LineNo  string `json:"line_no"`
		Label   string `json:"label"`
		Kind    string `json:"kind"`
		Formula string `json:"formula"`
		Side    any    `json:"side"`
		Section any    `json:"section"`
	} `json:"rows"`
	Checks []struct {
		Code           string `json:"code"`
		Label          string `json:"label"`
		Formula        string `json:"formula"`
		DefaultVisible *bool  `json:"default_visible"`
	} `json:"checks"`
}

type formulaDocument struct {
	Reports []formulaReport `json:"reports"`
}

func loadFormulaDoc() (*formulaDocument, error) {
	data, err := fs.ReadFile(assetsFS, "seeds/report_formulas.json")
	if err != nil {
		return nil, err
	}
	var doc formulaDocument
	if err := json.Unmarshal(data, &doc); err != nil {
		return nil, err
	}
	return &doc, nil
}

func getReport(q dbtx, reportID, period string) (map[string]any, error) {
	if err := requirePeriod(period); err != nil {
		return nil, err
	}
	doc, err := loadFormulaDoc()
	if err != nil {
		return nil, err
	}
	var report *formulaReport
	for i := range doc.Reports {
		if doc.Reports[i].ID == reportID {
			report = &doc.Reports[i]
			break
		}
	}
	if report == nil {
		return nil, apiErrStatus(404, "REPORT_NOT_FOUND", "报表 %s 不存在", reportID)
	}
	ctx, err := newReportContext(q, period)
	if err != nil {
		return nil, err
	}
	col0, col1 := report.Columns[0].Key, report.Columns[1].Key
	values := map[string]map[string]int64{col0: {}, col1: {}}
	var rows []map[string]any
	for _, row := range report.Rows {
		node, err := parseFormula(row.Formula)
		if err != nil {
			return nil, err
		}
		rowValues := map[string]int64{}
		for _, column := range report.Columns {
			col := column.Key
			lineValues := values[col]
			resolve := func(name string, args []formulaValue) (formulaValue, error) {
				var result int64
				var err error
				if name == "line" {
					return formulaValue{intVal: lineValues[formulaToString(args[0])]}, nil
				}
				switch name {
				case "acct":
					result, err = ctx.acct(reportID, col, formulaToString(args[0]))
				case "debit_side":
					result, err = ctx.side(col, formulaToString(args[0]), "debit")
				case "credit_side":
					result, err = ctx.side(col, formulaToString(args[0]), "credit")
				case "cf":
					result, err = ctx.cf(col, formulaToString(args[0]))
				case "cash_opening":
					result, err = ctx.cashBalance(col, true)
				case "cash_closing":
					result, err = ctx.cashBalance(col, false)
				case "pnl_profit":
					result, err = ctx.pnlProfit(col)
				default:
					return formulaValue{}, apiErr("FORMULA_FUNCTION_UNKNOWN", "未知报表函数 %s", name)
				}
				return formulaValue{intVal: result}, err
			}
			v, err := evalFormula(node, resolve)
			if err != nil {
				return nil, err
			}
			values[col][row.LineNo] = v.intVal
			rowValues[col] = v.intVal
		}
		rows = append(rows, map[string]any{"line_no": row.LineNo, "label": row.Label, "kind": row.Kind, "side": row.Side, "section": row.Section, "primary_cents": rowValues[col0], "secondary_cents": rowValues[col1]})
	}
	var checks []map[string]any
	for _, check := range report.Checks {
		node, err := parseFormula(check.Formula)
		if err != nil {
			return nil, err
		}
		for i, column := range report.Columns {
			col := column.Key
			lineValues := values[col]
			resolve := func(name string, args []formulaValue) (formulaValue, error) {
				if name == "line" {
					return formulaValue{intVal: lineValues[formulaToString(args[0])]}, nil
				}
				var result int64
				var err error
				switch name {
				case "acct":
					result, err = ctx.acct(reportID, col, formulaToString(args[0]))
				case "debit_side":
					result, err = ctx.side(col, formulaToString(args[0]), "debit")
				case "credit_side":
					result, err = ctx.side(col, formulaToString(args[0]), "credit")
				case "cf":
					result, err = ctx.cf(col, formulaToString(args[0]))
				case "cash_opening":
					result, err = ctx.cashBalance(col, true)
				case "cash_closing":
					result, err = ctx.cashBalance(col, false)
				case "pnl_profit":
					result, err = ctx.pnlProfit(col)
				default:
					return formulaValue{}, apiErr("FORMULA_FUNCTION_UNKNOWN", "未知报表函数 %s", name)
				}
				return formulaValue{intVal: result}, err
			}
			v, err := evalFormula(node, resolve)
			if err != nil {
				return nil, err
			}
			visible := true
			if check.DefaultVisible != nil {
				visible = *check.DefaultVisible
			}
			colName := "primary"
			if i == 1 {
				colName = "secondary"
			}
			checks = append(checks, map[string]any{"code": check.Code, "label": check.Label, "column": colName, "passed": v.intVal == 0, "difference_cents": v.intVal, "default_visible": visible})
		}
	}
	if rows == nil {
		rows = []map[string]any{}
	}
	if checks == nil {
		checks = []map[string]any{}
	}
	return map[string]any{
		"report": reportID, "title": report.Title, "form_code": report.FormCode, "period": period,
		"currency": "CNY", "unit": "cent", "primary_heading": report.Columns[0].Heading, "secondary_heading": report.Columns[1].Heading,
		"rows": rows, "checks": checks, "generated_at": nowUTC(),
	}, nil
}

func exportReportXlsx(q dbtx, reportID, period string) ([]byte, error) {
	report, err := getReport(q, reportID, period)
	if err != nil {
		return nil, err
	}
	file := excelize.NewFile()
	defer file.Close()
	sheet := "报表"
	_ = file.SetSheetName("Sheet1", sheet)
	title := toStr(report["title"])
	_ = file.SetCellValue(sheet, "A1", fmt.Sprintf("%s（%s）", title, toStr(report["form_code"])))
	_ = file.SetCellValue(sheet, "A2", fmt.Sprintf("会计期间：%s    单位：元", period))
	headers := []string{"行次", "项目", "辅助信息", toStr(report["primary_heading"]), toStr(report["secondary_heading"])}
	for i, h := range headers {
		cell, _ := excelize.CoordinatesToCellName(i+1, 4)
		_ = file.SetCellValue(sheet, cell, h)
	}
	rows, _ := report["rows"].([]map[string]any)
	for ri, r := range rows {
		row := ri + 5
		_ = file.SetCellValue(sheet, fmt.Sprintf("A%d", row), r["line_no"])
		_ = file.SetCellValue(sheet, fmt.Sprintf("B%d", row), r["label"])
		_ = file.SetCellValue(sheet, fmt.Sprintf("C%d", row), toStr(r["side"]))
		_ = file.SetCellValue(sheet, fmt.Sprintf("D%d", row), float64(toInt(r["primary_cents"]))/100)
		_ = file.SetCellValue(sheet, fmt.Sprintf("E%d", row), float64(toInt(r["secondary_cents"]))/100)
	}
	_ = file.SetColWidth(sheet, "A", "A", 8)
	_ = file.SetColWidth(sheet, "B", "B", 42)
	_ = file.SetColWidth(sheet, "C", "C", 22)
	_ = file.SetColWidth(sheet, "D", "E", 18)
	buf, err := file.WriteToBuffer()
	if err != nil {
		return nil, err
	}
	return buf.Bytes(), nil
}

var _ = sql.ErrNoRows
