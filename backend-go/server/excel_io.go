package main

import (
	"bytes"
	"database/sql"
	"fmt"
	"sort"
	"strconv"
	"strings"

	"github.com/xuri/excelize/v2"
)

var accountExcelHeaders = []string{"科目编码", "科目名称", "上级科目编码", "类别", "方向", "辅助核算", "启用状态"}
var voucherExcelHeaders = []string{"凭证日期", "凭证字", "凭证号", "制单人", "行号", "摘要", "科目编码", "辅助核算ID", "借方金额(元)", "贷方金额(元)", "现金流量项目编码"}

var categoryFromLabel = map[string]string{"资产": "ASSET", "ASSET": "ASSET", "负债": "LIABILITY", "LIABILITY": "LIABILITY", "所有者权益": "EQUITY", "权益": "EQUITY", "EQUITY": "EQUITY", "成本": "COST", "COST": "COST", "损益": "PROFIT_LOSS", "PROFIT_LOSS": "PROFIT_LOSS"}
var categoryToLabel = map[string]string{"ASSET": "资产", "LIABILITY": "负债", "EQUITY": "所有者权益", "COST": "成本", "PROFIT_LOSS": "损益"}
var auxFromLabel = map[string]string{"客户": "customer", "customer": "customer", "供应商": "supplier", "supplier": "supplier", "部门": "department", "department": "department", "项目": "project", "project": "project"}
var auxToLabel = map[string]string{"customer": "客户", "supplier": "供应商", "department": "部门", "project": "项目"}

func headerIndex(records [][]string, expected []string, label string) (map[string]int, error) {
	if len(records) == 0 {
		return nil, apiErr("IMPORT_FAILED", "%s 文件为空", label)
	}
	index := map[string]int{}
	for i, h := range records[0] {
		index[strings.TrimSpace(h)] = i
	}
	for _, h := range expected {
		if _, ok := index[h]; !ok {
			return nil, apiErr("IMPORT_FAILED", "%s 缺少列：%s", label, h)
		}
	}
	return index, nil
}

func cellAt(record []string, index map[string]int, name string) string {
	i, ok := index[name]
	if !ok || i >= len(record) {
		return ""
	}
	return strings.TrimSpace(record[i])
}

func exportAccountsXlsx(q dbtx) ([]byte, error) {
	rows, err := queryMaps(q, "SELECT * FROM accounts ORDER BY code")
	if err != nil {
		return nil, err
	}
	file := excelize.NewFile()
	defer file.Close()
	sheet := "会计科目"
	_ = file.SetSheetName("Sheet1", sheet)
	for i, h := range accountExcelHeaders {
		cell, _ := excelize.CoordinatesToCellName(i+1, 1)
		_ = file.SetCellValue(sheet, cell, h)
	}
	for ri, r := range rows {
		aux := parseAuxTypes(toStr(r["aux_types"]))
		auxLabels := make([]string, 0, len(aux))
		for _, a := range aux {
			auxLabels = append(auxLabels, auxToLabel[a])
		}
		direction := "贷"
		if toInt(r["direction"]) == 1 {
			direction = "借"
		}
		active := "停用"
		if boolInt(r["is_active"]) {
			active = "启用"
		}
		values := []any{toStr(r["code"]), toStr(r["name"]), toStr(r["parent_code"]), categoryToLabel[toStr(r["category"])], direction, strings.Join(auxLabels, "/"), active}
		for ci, v := range values {
			cell, _ := excelize.CoordinatesToCellName(ci+1, ri+2)
			_ = file.SetCellValue(sheet, cell, v)
		}
	}
	_ = file.SetColWidth(sheet, "A", "A", 15)
	_ = file.SetColWidth(sheet, "B", "B", 28)
	_ = file.SetColWidth(sheet, "C", "C", 15)
	_ = file.SetColWidth(sheet, "D", "D", 14)
	_ = file.SetColWidth(sheet, "F", "F", 20)
	buf, err := file.WriteToBuffer()
	if err != nil {
		return nil, err
	}
	return buf.Bytes(), nil
}

func importAccountsXlsx(db *sql.DB, data []byte) (map[string]any, error) {
	file, err := excelize.OpenReader(bytes.NewReader(data))
	if err != nil {
		return nil, apiErr("IMPORT_FAILED", "无法读取科目 Excel 文件")
	}
	defer file.Close()
	sheets := file.GetSheetList()
	if len(sheets) == 0 {
		return nil, apiErr("IMPORT_FAILED", "科目 Excel 文件为空")
	}
	records, err := file.GetRows(sheets[0])
	if err != nil {
		return nil, apiErr("IMPORT_FAILED", "无法读取科目 Excel 文件")
	}
	index, err := headerIndex(records, accountExcelHeaders, "科目 Excel")
	if err != nil {
		return nil, err
	}
	current, err := listAccounts(db, "", false)
	if err != nil {
		return nil, err
	}
	existing := map[string]map[string]any{}
	for _, a := range current {
		existing[toStr(a["code"])] = a
	}
	type accountImport struct {
		payload map[string]any
		update  bool
	}
	var plans []accountImport
	seen := map[string]bool{}
	var errors []map[string]any
	for ri, rec := range records[1:] {
		if strings.TrimSpace(strings.Join(rec, "")) == "" {
			continue
		}
		rowNo := ri + 2
		code := cellAt(rec, index, "科目编码")
		name := cellAt(rec, index, "科目名称")
		if !accountCodeRe.MatchString(code) || name == "" {
			errors = append(errors, map[string]any{"row": rowNo, "message": "科目编码必须为 4-12 位数字且名称不能为空"})
			continue
		}
		if seen[code] {
			errors = append(errors, map[string]any{"row": rowNo, "message": "科目编码在文件中重复"})
			continue
		}
		seen[code] = true
		catToken := cellAt(rec, index, "类别")
		cat, ok := categoryFromLabel[catToken]
		if !ok {
			errors = append(errors, map[string]any{"row": rowNo, "message": "未知科目类别：" + catToken})
			continue
		}
		dirToken := cellAt(rec, index, "方向")
		if dirToken == "" {
			dirToken = "借"
		}
		var direction int64
		if dirToken == "借" || dirToken == "1" {
			direction = 1
		} else if dirToken == "贷" || dirToken == "-1" {
			direction = -1
		} else {
			errors = append(errors, map[string]any{"row": rowNo, "message": "方向只能填借或贷"})
			continue
		}
		var aux []any
		auxText := strings.NewReplacer("，", "/", "、", "/", ",", "/").Replace(cellAt(rec, index, "辅助核算"))
		auxValid := true
		for _, token := range strings.Split(auxText, "/") {
			token = strings.TrimSpace(token)
			if token == "" {
				continue
			}
			mapped, ok := auxFromLabel[token]
			if !ok {
				errors = append(errors, map[string]any{"row": rowNo, "message": "未知辅助核算类型：" + token})
				auxValid = false
				break
			}
			aux = append(aux, mapped)
		}
		if !auxValid {
			continue
		}
		if aux == nil {
			aux = []any{}
		}
		activeText := cellAt(rec, index, "启用状态")
		active := activeText == "" || activeText == "启用" || activeText == "是" || activeText == "1" || strings.EqualFold(activeText, "true")
		parent := cellAt(rec, index, "上级科目编码")
		if old := existing[code]; old != nil {
			if toStr(old["parent_code"]) != parent || toStr(old["category"]) != cat || toInt(old["direction"]) != direction {
				errors = append(errors, map[string]any{"row": rowNo, "message": "已存在科目不能通过 Excel 修改上级、类别或方向"})
				continue
			}
			plans = append(plans, accountImport{map[string]any{"code": code, "name": name, "aux_types": aux, "is_active": active}, true})
		} else {
			plans = append(plans, accountImport{map[string]any{"code": code, "name": name, "parent_code": parent, "category": cat, "direction": direction, "aux_types": aux, "is_active": active}, false})
		}
	}
	if len(errors) > 0 {
		if len(errors) > 50 {
			errors = errors[:50]
		}
		e := apiErr("IMPORT_FAILED", "科目 Excel 存在错误，未导入任何数据")
		e.Details = map[string]any{"errors": errors}
		return nil, e
	}
	sort.SliceStable(plans, func(i, j int) bool {
		if len(toStr(plans[i].payload["code"])) != len(toStr(plans[j].payload["code"])) {
			return len(toStr(plans[i].payload["code"])) < len(toStr(plans[j].payload["code"]))
		}
		return toStr(plans[i].payload["code"]) < toStr(plans[j].payload["code"])
	})
	created, updated := 0, 0
	for _, plan := range plans {
		code := toStr(plan.payload["code"])
		if plan.update {
			if _, err := updateAccount(db, code, plan.payload); err != nil {
				return nil, err
			}
			updated++
		} else {
			if _, err := createAccount(db, plan.payload); err != nil {
				return nil, err
			}
			created++
		}
	}
	return map[string]any{"created": created, "updated": updated, "skipped": len(seen) - created - updated}, nil
}

func exportVouchersXlsx(q dbtx, period, status string) ([]byte, error) {
	if err := requirePeriod(period); err != nil {
		return nil, err
	}
	sqlText := `SELECT v.voucher_date, v.voucher_word, v.voucher_no, v.prepared_by, vl.line_no, vl.summary, vl.account_code, vl.aux_item_id, vl.debit_cents, vl.credit_cents, vl.cash_flow_code
		FROM voucher_lines vl JOIN vouchers v ON v.id=vl.voucher_id WHERE v.period = ?`
	args := []any{period}
	if status != "" {
		sqlText += " AND v.status = ?"
		args = append(args, status)
	}
	sqlText += " ORDER BY v.voucher_date, v.voucher_word, v.voucher_no, vl.line_no, vl.id"
	rows, err := queryMaps(q, sqlText, args...)
	if err != nil {
		return nil, err
	}
	file := excelize.NewFile()
	defer file.Close()
	sheet := "凭证分录"
	_ = file.SetSheetName("Sheet1", sheet)
	for i, h := range voucherExcelHeaders {
		cell, _ := excelize.CoordinatesToCellName(i+1, 1)
		_ = file.SetCellValue(sheet, cell, h)
	}
	for ri, r := range rows {
		values := []any{toStr(r["voucher_date"]), toStr(r["voucher_word"]), toInt(r["voucher_no"]), toStr(r["prepared_by"]), toInt(r["line_no"]), toStr(r["summary"]), toStr(r["account_code"]), r["aux_item_id"], float64(toInt(r["debit_cents"])) / 100, float64(toInt(r["credit_cents"])) / 100, toStr(r["cash_flow_code"])}
		for ci, v := range values {
			cell, _ := excelize.CoordinatesToCellName(ci+1, ri+2)
			_ = file.SetCellValue(sheet, cell, v)
		}
	}
	_ = file.SetColWidth(sheet, "B", "C", 9)
	_ = file.SetColWidth(sheet, "F", "F", 28)
	_ = file.SetColWidth(sheet, "I", "J", 15)
	buf, err := file.WriteToBuffer()
	if err != nil {
		return nil, err
	}
	return buf.Bytes(), nil
}

func parseYuanExcel(value string) (int64, error) {
	value = strings.TrimSpace(value)
	if value == "" {
		return 0, nil
	}
	if !moneyRe.MatchString(strings.ReplaceAll(value, ",", "")) {
		return 0, fmt.Errorf("金额不是有效数字")
	}
	return amountToCentsAllowZero(strings.ReplaceAll(value, ",", ""))
}

func amountToCentsAllowZero(text string) (int64, error) {
	neg := strings.HasPrefix(text, "-")
	text = strings.TrimPrefix(strings.TrimPrefix(text, "+"), "-")
	parts := strings.SplitN(text, ".", 2)
	whole, err := strconv.ParseInt(parts[0], 10, 64)
	if err != nil {
		return 0, err
	}
	var frac int64
	if len(parts) == 2 {
		frac, _ = strconv.ParseInt(parts[1], 10, 64)
		if len(parts[1]) == 1 {
			frac *= 10
		}
	}
	result := whole*100 + frac
	if neg {
		result = -result
	}
	return result, nil
}

func importVouchersXlsx(db *sql.DB, data []byte) (map[string]any, error) {
	file, err := excelize.OpenReader(bytes.NewReader(data))
	if err != nil {
		return nil, apiErr("IMPORT_FAILED", "无法读取凭证 Excel 文件")
	}
	defer file.Close()
	sheets := file.GetSheetList()
	if len(sheets) == 0 {
		return nil, apiErr("IMPORT_FAILED", "凭证 Excel 文件为空")
	}
	records, err := file.GetRows(sheets[0])
	if err != nil {
		return nil, apiErr("IMPORT_FAILED", "无法读取凭证 Excel 文件")
	}
	index, err := headerIndex(records, voucherExcelHeaders, "凭证 Excel")
	if err != nil {
		return nil, err
	}
	type groupKey struct {
		date, word, prepared string
		number               int64
	}
	groups := map[groupKey][]map[string]any{}
	var keys []groupKey
	var errors []map[string]any
	for ri, rec := range records[1:] {
		if strings.TrimSpace(strings.Join(rec, "")) == "" {
			continue
		}
		rowNo := ri + 2
		date := cellAt(rec, index, "凭证日期")
		if len(date) > 10 {
			date = date[:10]
		}
		if err := validDate(date); err != nil {
			errors = append(errors, map[string]any{"row": rowNo, "message": "凭证日期无效"})
			continue
		}
		number, errNumber := strconv.ParseInt(cellAt(rec, index, "凭证号"), 10, 64)
		lineNo, errLine := strconv.ParseInt(cellAt(rec, index, "行号"), 10, 64)
		debit, errDebit := parseYuanExcel(cellAt(rec, index, "借方金额(元)"))
		credit, errCredit := parseYuanExcel(cellAt(rec, index, "贷方金额(元)"))
		auxText := cellAt(rec, index, "辅助核算ID")
		var aux any
		if auxText != "" {
			if n, err := strconv.ParseInt(auxText, 10, 64); err == nil {
				aux = n
			}
		}
		if errNumber != nil || errLine != nil || errDebit != nil || errCredit != nil {
			errors = append(errors, map[string]any{"row": rowNo, "message": "凭证号、行号或金额格式无效"})
			continue
		}
		word := cellAt(rec, index, "凭证字")
		if word == "" {
			word = "记"
		}
		prepared := cellAt(rec, index, "制单人")
		if prepared == "" {
			prepared = "导入"
		}
		k := groupKey{date, word, prepared, number}
		if _, ok := groups[k]; !ok {
			keys = append(keys, k)
		}
		groups[k] = append(groups[k], map[string]any{"line_no": lineNo, "summary": cellAt(rec, index, "摘要"), "account_code": cellAt(rec, index, "科目编码"), "aux_item_id": aux, "debit_cents": debit, "credit_cents": credit, "cash_flow_code": emptyToNil(cellAt(rec, index, "现金流量项目编码"))})
	}
	if len(errors) > 0 {
		if len(errors) > 50 {
			errors = errors[:50]
		}
		e := apiErr("IMPORT_FAILED", "凭证 Excel 存在错误，未导入任何数据")
		e.Details = map[string]any{"errors": errors}
		return nil, e
	}
	sort.SliceStable(keys, func(i, j int) bool {
		if keys[i].date != keys[j].date {
			return keys[i].date < keys[j].date
		}
		if keys[i].word != keys[j].word {
			return keys[i].word < keys[j].word
		}
		return keys[i].number < keys[j].number
	})
	var preparedPayloads []map[string]any
	for _, k := range keys {
		lines := groups[k]
		sort.Slice(lines, func(i, j int) bool { return toInt(lines[i]["line_no"]) < toInt(lines[j]["line_no"]) })
		for i, line := range lines {
			if toInt(line["line_no"]) != int64(i+1) {
				return nil, apiErr("IMPORT_FAILED", "凭证 %s %s-%d 的行号必须从 1 连续递增", k.date, k.word, k.number)
			}
		}
		rawLines := make([]any, 0, len(lines))
		for _, line := range lines {
			rawLines = append(rawLines, map[string]any{"summary": line["summary"], "account_code": line["account_code"], "aux_item_id": line["aux_item_id"], "debit_cents": line["debit_cents"], "credit_cents": line["credit_cents"], "cash_flow_code": line["cash_flow_code"]})
		}
		preparedPayloads = append(preparedPayloads, map[string]any{"voucher_date": k.date, "voucher_word": k.word, "voucher_no": k.number, "prepared_by": k.prepared, "lines": rawLines})
	}
	for _, payload := range preparedPayloads {
		lines := normalizeLines(payload["lines"].([]any))
		if err := validateVoucherLines(db, lines); err != nil {
			return nil, err
		}
	}
	err = beginTx(db, func(tx *sql.Tx) error {
		for _, payload := range preparedPayloads {
			if _, err := insertVoucherTx(tx, payload, "MANUAL", toStr(payload["prepared_by"])); err != nil {
				return err
			}
		}
		return nil
	})
	if err != nil {
		return nil, err
	}
	return map[string]any{"created": len(preparedPayloads), "updated": 0, "skipped": 0}, nil
}
