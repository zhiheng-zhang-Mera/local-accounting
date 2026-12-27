package main

import (
	"bytes"
	"crypto/sha256"
	"database/sql"
	"encoding/csv"
	"encoding/hex"
	"fmt"
	"regexp"
	"strconv"
	"strings"

	"github.com/xuri/excelize/v2"
)

var bankHeaders = []string{"tx_date", "counterparty", "summary", "amount"}

type bankRow struct {
	row                                    int
	date, counterparty, summary, amountRaw string
}

func parseBankRowsCSV(data []byte) ([]bankRow, error) {
	data = bytes.TrimPrefix(data, []byte{0xEF, 0xBB, 0xBF})
	reader := csv.NewReader(bytes.NewReader(data))
	reader.FieldsPerRecord = -1
	records, err := reader.ReadAll()
	if err != nil {
		return nil, apiErr("BANK_IMPORT_INVALID", "CSV 文件无法解析：%v", err)
	}
	if len(records) == 0 {
		return nil, apiErr("BANK_IMPORT_INVALID", "银行流水文件为空")
	}
	index := map[string]int{}
	for i, h := range records[0] {
		index[strings.TrimSpace(h)] = i
	}
	for _, h := range bankHeaders {
		if _, ok := index[h]; !ok {
			return nil, apiErr("BANK_IMPORT_INVALID", "CSV 表头缺少列：%s（需要 tx_date,counterparty,summary,amount）", h)
		}
	}
	var rows []bankRow
	for i, rec := range records[1:] {
		if strings.TrimSpace(strings.Join(rec, "")) == "" {
			continue
		}
		get := func(name string) string {
			pos := index[name]
			if pos < len(rec) {
				return rec[pos]
			}
			return ""
		}
		rows = append(rows, bankRow{i + 2, get("tx_date"), get("counterparty"), get("summary"), get("amount")})
	}
	return rows, nil
}

func parseBankRowsXLSX(data []byte) ([]bankRow, error) {
	file, err := excelize.OpenReader(bytes.NewReader(data))
	if err != nil {
		return nil, apiErr("BANK_IMPORT_INVALID", "无法读取 Excel 文件，请确认是有效的 .xlsx 工作簿")
	}
	defer file.Close()
	sheets := file.GetSheetList()
	if len(sheets) == 0 {
		return nil, apiErr("BANK_IMPORT_INVALID", "银行流水文件为空")
	}
	records, err := file.GetRows(sheets[0])
	if err != nil {
		return nil, apiErr("BANK_IMPORT_INVALID", "无法读取 Excel 工作表")
	}
	if len(records) == 0 {
		return nil, apiErr("BANK_IMPORT_INVALID", "银行流水文件为空")
	}
	index := map[string]int{}
	for i, h := range records[0] {
		index[strings.TrimSpace(h)] = i
	}
	for _, h := range bankHeaders {
		if _, ok := index[h]; !ok {
			return nil, apiErr("BANK_IMPORT_INVALID", "Excel 首行缺少列：%s（需要 tx_date,counterparty,summary,amount）", h)
		}
	}
	var rows []bankRow
	for i, rec := range records[1:] {
		if strings.TrimSpace(strings.Join(rec, "")) == "" {
			continue
		}
		get := func(name string) string {
			pos := index[name]
			if pos < len(rec) {
				return rec[pos]
			}
			return ""
		}
		rows = append(rows, bankRow{i + 2, get("tx_date"), get("counterparty"), get("summary"), get("amount")})
	}
	return rows, nil
}

var moneyRe = regexp.MustCompile(`^[+-]?(?:\d+)(?:\.\d{1,2})?$`)

func amountToCents(v any) (int64, error) {
	text := strings.TrimSpace(strings.ReplaceAll(toStr(v), ",", ""))
	if text == "" {
		return 0, fmt.Errorf("金额不能为空")
	}
	// Excelize may render integer-like floats as "1e+06"; expand through float only for exponent forms.
	if strings.ContainsAny(text, "eE") {
		f, err := strconv.ParseFloat(text, 64)
		if err != nil {
			return 0, fmt.Errorf("金额不是有效数字")
		}
		text = strconv.FormatFloat(f, 'f', -1, 64)
	}
	if !moneyRe.MatchString(text) {
		return 0, fmt.Errorf("金额不是有效数字，最多保留两位小数")
	}
	neg := strings.HasPrefix(text, "-")
	text = strings.TrimPrefix(strings.TrimPrefix(text, "+"), "-")
	parts := strings.SplitN(text, ".", 2)
	whole, _ := strconv.ParseInt(parts[0], 10, 64)
	frac := int64(0)
	if len(parts) == 2 {
		frac, _ = strconv.ParseInt(parts[1], 10, 64)
		if len(parts[1]) == 1 {
			frac *= 10
		}
	}
	cents := whole*100 + frac
	if neg {
		cents = -cents
	}
	if cents == 0 {
		return 0, fmt.Errorf("金额不能为 0")
	}
	return cents, nil
}

func importBankStatements(db *sql.DB, filename string, data []byte, accountCode string) (map[string]any, error) {
	infos, err := accountInfos(db)
	if err != nil {
		return nil, err
	}
	byCode := map[string]AccountInfo{}
	for _, a := range infos {
		byCode[a.Code] = a
	}
	account, ok := byCode[accountCode]
	if !ok {
		return nil, apiErr("ACCOUNT_NOT_FOUND", "科目 %s 不存在", accountCode)
	}
	if !account.IsLeaf || !account.IsActive {
		return nil, apiErr("ACCOUNT_NOT_LEAF", "银行流水必须导入到启用的末级现金/银行科目")
	}
	if !cashLeafCodes(infos)[accountCode] {
		return nil, apiErr("BANK_ACCOUNT_INVALID", "银行流水只能导入到库存现金、银行存款或其他货币资金末级科目")
	}
	lower := strings.ToLower(filename)
	if !strings.HasSuffix(lower, ".csv") && !strings.HasSuffix(lower, ".xlsx") {
		return nil, apiErr("BANK_IMPORT_INVALID", "仅支持 .csv 或 .xlsx 银行流水文件")
	}
	var rows []bankRow
	if strings.HasSuffix(lower, ".csv") {
		rows, err = parseBankRowsCSV(data)
	} else {
		rows, err = parseBankRowsXLSX(data)
	}
	if err != nil {
		return nil, err
	}
	if len(rows) == 0 {
		return nil, apiErr("BANK_IMPORT_INVALID", "文件中没有可导入的流水记录")
	}
	if len(rows) > 5000 {
		return nil, apiErr("BANK_IMPORT_INVALID", "单次导入最多 5000 条银行流水")
	}
	type parsedRow struct {
		date, counterparty, summary string
		cents                      int64
	}
	var parsed []parsedRow
	var errs []map[string]any
	for _, r := range rows {
		date := strings.TrimSpace(r.date)
		if len(date) > 10 {
			date = date[:10]
		}
		if err := validDate(date); err != nil {
			errs = append(errs, map[string]any{"row": r.row, "message": "交易日期必须为 YYYY-MM-DD"})
			continue
		}
		cents, err := amountToCents(r.amountRaw)
		if err != nil {
			errs = append(errs, map[string]any{"row": r.row, "message": err.Error()})
			continue
		}
		parsed = append(parsed, parsedRow{date, strings.TrimSpace(r.counterparty), strings.TrimSpace(r.summary), cents})
	}
	if len(errs) > 0 {
		if len(errs) > 50 {
			errs = errs[:50]
		}
		e := apiErr("BANK_IMPORT_INVALID", "银行流水存在无效行，未导入任何数据")
		e.Details = map[string]any{"errors": errs}
		return nil, e
	}
	hash := sha256.Sum256(data)
	hashHex := hex.EncodeToString(hash[:])
	now := nowUTC()
	var batchID int64
	err = beginTx(db, func(tx *sql.Tx) error {
		res, err := tx.Exec("INSERT INTO bank_import_batches(file_name,file_sha256,account_code,total_rows,created_at) VALUES(?,?,?,?,?)", filename, hashHex, accountCode, len(parsed), now)
		if err != nil {
			return err
		}
		batchID, _ = res.LastInsertId()
		for _, p := range parsed {
			if _, err := tx.Exec("INSERT INTO bank_statements(account_code,tx_date,counterparty,summary,amount_cents,import_batch_id,created_at) VALUES(?,?,?,?,?,?,?)", accountCode, p.date, p.counterparty, p.summary, p.cents, batchID, now); err != nil {
				return err
			}
		}
		return insertAudit(tx, "BANK_IMPORT", "bank_import_batch", batchID, nil, "system", map[string]any{"file_name": filename, "rows": len(parsed)})
	})
	if err != nil {
		return nil, err
	}
	return map[string]any{"batch_id": batchID, "file_name": filename, "account_code": accountCode, "total_rows": len(parsed), "file_sha256": hashHex}, nil
}

func listBankStatements(q dbtx, accountCode string, batchID *int64, linked string, page, pageSize int) (map[string]any, error) {
	where := "1=1"
	var args []any
	if accountCode != "" {
		where += " AND account_code = ?"
		args = append(args, accountCode)
	}
	if batchID != nil {
		where += " AND import_batch_id = ?"
		args = append(args, *batchID)
	}
	if linked == "linked" {
		where += " AND linked_voucher_id IS NOT NULL"
	} else if linked == "unlinked" {
		where += " AND linked_voucher_id IS NULL"
	}
	count, err := queryOne(q, "SELECT COUNT(*) AS c FROM bank_statements WHERE "+where, args...)
	if err != nil {
		return nil, err
	}
	rows, err := queryMaps(q, "SELECT * FROM bank_statements WHERE "+where+" ORDER BY tx_date DESC, id DESC LIMIT ? OFFSET ?", append(args, pageSize, (page-1)*pageSize)...)
	if err != nil {
		return nil, err
	}
	if rows == nil {
		rows = []map[string]any{}
	}
	return map[string]any{"items": rows, "total": toInt(count["c"]), "page": page, "page_size": pageSize}, nil
}

func generateBankVouchers(db *sql.DB, payload map[string]any) (map[string]any, error) {
	actor := toStr(payload["actor"])
	rawItems, _ := payload["items"].([]any)
	if len(rawItems) == 0 {
		return nil, apiErr("BANK_MAPPING_REQUIRED", "至少选择一条银行流水并指定对方科目")
	}
	infos, err := accountInfos(db)
	if err != nil {
		return nil, err
	}
	byCode := map[string]AccountInfo{}
	for _, a := range infos {
		byCode[a.Code] = a
	}
	cashLeaves := cashLeafCodes(infos)
	seen := map[int64]bool{}
	var createdIDs []int64
	err = beginTx(db, func(tx *sql.Tx) error {
		for _, raw := range rawItems {
			mapping, _ := raw.(map[string]any)
			statementID := toInt(mapping["statement_id"])
			if seen[statementID] {
				return apiErr("BANK_STATEMENT_DUPLICATE", "银行流水 %d 在本次映射中重复出现", statementID)
			}
			seen[statementID] = true
			statement, err := queryOne(tx, "SELECT * FROM bank_statements WHERE id = ?", statementID)
			if err != nil {
				return err
			}
			if statement == nil {
				return apiErrStatus(404, "BANK_STATEMENT_NOT_FOUND", "银行流水 %d 不存在", statementID)
			}
			if statement["linked_voucher_id"] != nil {
				return apiErrStatus(409, "BANK_STATEMENT_ALREADY_LINKED", "银行流水 %d 已生成过凭证", statementID)
			}
			bankAccount, ok := byCode[toStr(statement["account_code"])]
			if !ok || !bankAccount.IsLeaf || !bankAccount.IsActive {
				return apiErr("ACCOUNT_NOT_LEAF", "银行流水所属科目 %s 不可用", toStr(statement["account_code"]))
			}
			counterCode := toStr(mapping["counter_account_code"])
			counterAccount, ok := byCode[counterCode]
			if !ok {
				return apiErr("ACCOUNT_NOT_FOUND", "对方科目 %s 不存在", counterCode)
			}
			if !counterAccount.IsLeaf || !counterAccount.IsActive {
				return apiErr("ACCOUNT_NOT_LEAF", "对方科目 %s 必须是启用的末级科目", counterCode)
			}
			counterIsCash := cashLeaves[counterCode]
			var cashFlowCode any
			if !counterIsCash {
				cashFlowCode = emptyToNil(mapping["cash_flow_code"])
				if cashFlowCode == nil {
					e := apiErr("CASH_FLOW_REQUIRED", "银行流水 %d 转入/转出非现金科目时必须指定现金流量项目", statementID)
					e.Details = map[string]any{"statement_id": statementID, "line_nos": []int{1}}
					return e
				}
			}
			amount := toInt(statement["amount_cents"])
			abs := amount
			if abs < 0 {
				abs = -abs
			}
			summary := toStr(mapping["summary"])
			if summary == "" {
				summary = toStr(statement["summary"])
			}
			if summary == "" {
				summary = toStr(statement["counterparty"])
			}
			if summary == "" {
				summary = "银行流水生成凭证"
			}
			counterAux := nullableInt(mapping["counter_aux_item_id"])
			var lines []any
			if amount > 0 {
				lines = []any{
					map[string]any{"summary": summary, "account_code": bankAccount.Code, "aux_item_id": nil, "debit_cents": abs, "credit_cents": 0, "cash_flow_code": cashFlowCode},
					map[string]any{"summary": summary, "account_code": counterAccount.Code, "aux_item_id": counterAux, "debit_cents": 0, "credit_cents": abs, "cash_flow_code": nil},
				}
			} else {
				lines = []any{
					map[string]any{"summary": summary, "account_code": counterAccount.Code, "aux_item_id": counterAux, "debit_cents": abs, "credit_cents": 0, "cash_flow_code": nil},
					map[string]any{"summary": summary, "account_code": bankAccount.Code, "aux_item_id": nil, "debit_cents": 0, "credit_cents": abs, "cash_flow_code": cashFlowCode},
				}
			}
			voucherPayload := map[string]any{"voucher_date": toStr(statement["tx_date"]), "voucher_word": "记", "prepared_by": actor, "lines": lines}
			voucherID, err := insertVoucherTx(tx, voucherPayload, "BANK_IMPORT", actor)
			if err != nil {
				return err
			}
			if _, err := tx.Exec("UPDATE bank_statements SET linked_voucher_id = ? WHERE id = ?", voucherID, statementID); err != nil {
				return err
			}
			if err := insertAudit(tx, "BANK_STATEMENT_GENERATE", "bank_statement", statementID, toStr(statement["tx_date"])[:7], actor, map[string]any{"voucher_id": voucherID}); err != nil {
				return err
			}
			createdIDs = append(createdIDs, voucherID)
		}
		return nil
	})
	if err != nil {
		return nil, err
	}
	vouchers := make([]map[string]any, 0, len(createdIDs))
	for _, id := range createdIDs {
		v, err := getVoucher(db, id)
		if err != nil {
			return nil, err
		}
		vouchers = append(vouchers, v)
	}
	return map[string]any{"vouchers": vouchers}, nil
}
