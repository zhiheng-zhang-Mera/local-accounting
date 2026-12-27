package main

import (
	"archive/zip"
	"bytes"
	"database/sql"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"path"
	"path/filepath"
	"sort"
	"strings"
	"time"

	"github.com/google/uuid"
)

func listAuditLogs(q dbtx, action, entityType, entityID string, page, pageSize int) (map[string]any, error) {
	where := "1=1"
	var args []any
	if action != "" {
		where += " AND action = ?"
		args = append(args, action)
	}
	if entityType != "" {
		where += " AND entity_type = ?"
		args = append(args, entityType)
	}
	if entityID != "" {
		where += " AND entity_id = ?"
		args = append(args, entityID)
	}
	count, err := queryOne(q, "SELECT COUNT(*) AS c FROM audit_logs WHERE "+where, args...)
	if err != nil {
		return nil, err
	}
	items, err := queryMaps(q, "SELECT * FROM audit_logs WHERE "+where+" ORDER BY occurred_at DESC, id DESC LIMIT ? OFFSET ?", append(args, pageSize, (page-1)*pageSize)...)
	if err != nil {
		return nil, err
	}
	for _, item := range items {
		var detail any
		if err := json.Unmarshal([]byte(toStr(item["detail"])), &detail); err != nil {
			detail = map[string]any{"raw": toStr(item["detail"])}
		}
		item["detail"] = detail
	}
	if items == nil {
		items = []map[string]any{}
	}
	return map[string]any{"items": items, "total": toInt(count["c"]), "page": page, "page_size": pageSize}, nil
}

func verifyIssue(code, entityType string, entityID any, message string) map[string]any {
	return map[string]any{"code": code, "severity": "ERROR", "entity_type": entityType, "entity_id": fmt.Sprint(entityID), "message": message}
}

func verifyLedger(db *sql.DB, ledgerID string) (map[string]any, error) {
	var issues []map[string]any
	integrity, err := queryOne(db, "PRAGMA integrity_check")
	if err != nil {
		return nil, err
	}
	okText := ""
	for _, v := range integrity {
		okText = toStr(v)
		break
	}
	if okText != "ok" {
		issues = append(issues, verifyIssue("INTEGRITY_CHECK", "database", ledgerID, "SQLite integrity_check: "+okText))
	}
	fk, err := queryMaps(db, "PRAGMA foreign_key_check")
	if err != nil {
		return nil, err
	}
	for _, row := range fk {
		issues = append(issues, verifyIssue("FOREIGN_KEY", "database", ledgerID, fmt.Sprintf("外键异常：%v", row)))
	}
	vouchers, err := queryMaps(db, "SELECT * FROM vouchers ORDER BY id")
	if err != nil {
		return nil, err
	}
	for _, v := range vouchers {
		lines, err := queryMaps(db, "SELECT * FROM voucher_lines WHERE voucher_id = ?", toInt(v["id"]))
		if err != nil {
			return nil, err
		}
		if len(lines) < 2 {
			issues = append(issues, verifyIssue("VOUCHER_LINE_COUNT", "voucher", v["id"], "凭证分录少于两行"))
		}
		var debit, credit int64
		for _, l := range lines {
			debit += toInt(l["debit_cents"])
			credit += toInt(l["credit_cents"])
			account, err := queryOne(db, "SELECT is_leaf,is_active FROM accounts WHERE code=?", toStr(l["account_code"]))
			if err != nil {
				return nil, err
			}
			if account == nil || !boolInt(account["is_leaf"]) || !boolInt(account["is_active"]) {
				issues = append(issues, verifyIssue("INVALID_ACCOUNT", "voucher_line", l["id"], "分录使用了非末级或停用科目"))
			}
			if (toInt(l["debit_cents"]) > 0) == (toInt(l["credit_cents"]) > 0) {
				issues = append(issues, verifyIssue("INVALID_LINE_AMOUNT", "voucher_line", l["id"], "分录金额不是恰好单边大于 0"))
			}
		}
		if debit != credit {
			issues = append(issues, verifyIssue("UNBALANCED_VOUCHER", "voucher", v["id"], fmt.Sprintf("借贷不平衡：借 %d / 贷 %d", debit, credit)))
		}
	}
	expectedRows, err := queryMaps(db, `SELECT c.aux_item_id AS customer_id,
		COALESCE((SELECT SUM(CASE WHEN trade_type='SELL' THEN total_amount_cents ELSE 0 END) FROM customer_trades WHERE customer_id=c.aux_item_id),0) AS sales,
		COALESCE((SELECT SUM(CASE WHEN trade_type='BUY' THEN total_amount_cents ELSE 0 END) FROM customer_trades WHERE customer_id=c.aux_item_id),0) AS purchases,
		COALESCE((SELECT SUM(freight_cents) FROM customer_trades WHERE customer_id=c.aux_item_id),0) AS freight,
		COALESCE((SELECT SUM(CASE WHEN trade_type='SELL' THEN cost_cents ELSE 0 END) FROM customer_trades WHERE customer_id=c.aux_item_id),0) AS cost,
		COALESCE((SELECT SUM(profit_cents) FROM customer_trades WHERE customer_id=c.aux_item_id),0) AS profit,
		COALESCE((SELECT SUM(CASE WHEN direction='IN' THEN amount_cents ELSE 0 END) FROM customer_cash_flows WHERE customer_id=c.aux_item_id),0) AS cash_in,
		COALESCE((SELECT SUM(CASE WHEN direction='OUT' THEN amount_cents ELSE 0 END) FROM customer_cash_flows WHERE customer_id=c.aux_item_id),0) AS cash_out
		FROM customer_companies c`)
	if err != nil {
		return nil, err
	}
	actualRows, err := queryMaps(db, "SELECT * FROM customer_company_totals")
	if err != nil {
		return nil, err
	}
	actual := map[int64]map[string]any{}
	for _, r := range actualRows {
		actual[toInt(r["customer_id"])] = r
	}
	for _, e := range expectedRows {
		cid := toInt(e["customer_id"])
		a := actual[cid]
		if a == nil {
			issues = append(issues, verifyIssue("CUSTOMER_TOTAL_MISSING", "customer_company", cid, "缺少客户持续总额记录"))
			continue
		}
		checks := map[string]int64{
			"total_sales_cents": toInt(e["sales"]), "total_purchases_cents": toInt(e["purchases"]),
			"continuous_total_cents": toInt(e["sales"]) + toInt(e["purchases"]), "total_freight_cents": toInt(e["freight"]),
			"total_cost_cents": toInt(e["cost"]), "total_profit_cents": toInt(e["profit"]),
			"total_cash_in_cents": toInt(e["cash_in"]), "total_cash_out_cents": toInt(e["cash_out"]),
			"receivable_cents": toInt(e["sales"]) - toInt(e["cash_in"]), "payable_cents": toInt(e["purchases"]) - toInt(e["cash_out"]),
		}
		for field, value := range checks {
			if toInt(a[field]) != value {
				issues = append(issues, verifyIssue("CUSTOMER_TOTAL_MISMATCH", "customer_company", cid, fmt.Sprintf("%s 应为 %d，实际为 %v", field, value, a[field])))
			}
		}
	}
	if issues == nil {
		issues = []map[string]any{}
	}
	return map[string]any{"ledger_id": ledgerID, "checked_at": nowUTC(), "ok": len(issues) == 0, "issues": issues}, nil
}

func exportBackupZip(m *ledgerManager, db *sql.DB, ledgerID string) ([]byte, error) {
	tempDir, err := os.MkdirTemp("", "hengzhang-backup-*")
	if err != nil {
		return nil, err
	}
	defer os.RemoveAll(tempDir)
	snapshot := filepath.Join(tempDir, ledgerID+".db")
	quoted := strings.ReplaceAll(snapshot, "'", "''")
	if _, err := db.Exec("VACUUM INTO '" + quoted + "'"); err != nil {
		return nil, err
	}
	var buf bytes.Buffer
	zw := zip.NewWriter(&buf)
	addFile := func(absPath, zipName string) error {
		f, err := os.Open(absPath)
		if err != nil {
			return err
		}
		defer f.Close()
		header := &zip.FileHeader{Name: zipName, Method: zip.Deflate}
		info, _ := f.Stat()
		if info != nil {
			header.Modified = info.ModTime()
		}
		w, err := zw.CreateHeader(header)
		if err != nil {
			return err
		}
		_, err = io.Copy(w, f)
		return err
	}
	if err := addFile(snapshot, "ledger/"+ledgerID+".db"); err != nil {
		zw.Close()
		return nil, err
	}
	attDir := filepath.Join(m.attachmentsDir, ledgerID)
	_ = filepath.Walk(attDir, func(p string, info os.FileInfo, err error) error {
		if err != nil || info == nil || info.IsDir() {
			return nil
		}
		rel, _ := filepath.Rel(m.dataDir, p)
		_ = addFile(p, filepath.ToSlash(rel))
		return nil
	})
	if err := zw.Close(); err != nil {
		return nil, err
	}
	return buf.Bytes(), nil
}

func restoreBackupZip(m *ledgerManager, data []byte, name string) (map[string]any, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	zr, err := zip.NewReader(bytes.NewReader(data), int64(len(data)))
	if err != nil {
		return nil, apiErr("BACKUP_INVALID", "上传的文件不是有效的 ZIP 备份包")
	}
	var dbEntry *zip.File
	for _, f := range zr.File {
		normalized := strings.ReplaceAll(f.Name, "\\", "/")
		if strings.HasPrefix(normalized, "/") || strings.Contains("/"+normalized+"/", "/../") {
			return nil, apiErr("BACKUP_INVALID", "备份包包含不安全的路径")
		}
		if strings.HasSuffix(strings.ToLower(f.Name), ".db") && !f.FileInfo().IsDir() {
			if dbEntry != nil {
				return nil, apiErr("BACKUP_INVALID", "备份包必须且只能包含一个账套 .db 文件")
			}
			dbEntry = f
		}
	}
	if dbEntry == nil {
		return nil, apiErr("BACKUP_INVALID", "备份包必须且只能包含一个账套 .db 文件")
	}
	oldID := strings.TrimSuffix(path.Base(dbEntry.Name), filepath.Ext(dbEntry.Name))
	readZip := func(f *zip.File) ([]byte, error) {
		rc, err := f.Open()
		if err != nil {
			return nil, err
		}
		defer rc.Close()
		return io.ReadAll(rc)
	}
	dbBytes, err := readZip(dbEntry)
	if err != nil {
		return nil, apiErr("BACKUP_INVALID", "无法读取备份数据库")
	}
	tempDir, err := os.MkdirTemp("", "hengzhang-restore-*")
	if err != nil {
		return nil, err
	}
	defer os.RemoveAll(tempDir)
	probePath := filepath.Join(tempDir, "restore.db")
	if err := os.WriteFile(probePath, dbBytes, 0o644); err != nil {
		return nil, err
	}
	newID := uuid.NewString()
	probe, err := sql.Open("sqlite", probePath)
	if err != nil {
		return nil, err
	}
	probe.SetMaxOpenConns(1)
	checkRow, err := queryOne(probe, "PRAGMA integrity_check")
	integrity := ""
	for _, v := range checkRow {
		integrity = toStr(v)
		break
	}
	if err != nil || integrity != "ok" {
		probe.Close()
		return nil, apiErr("BACKUP_INVALID", "备份数据库完整性检查失败")
	}
	fk, err := queryMaps(probe, "PRAGMA foreign_key_check")
	if err != nil {
		probe.Close()
		return nil, err
	}
	if len(fk) > 0 {
		probe.Close()
		return nil, apiErr("BACKUP_INVALID", "备份数据库存在外键异常，拒绝恢复")
	}
	versionRow, err := queryOne(probe, "SELECT value FROM schema_meta WHERE key = 'schema_version'")
	if err != nil || versionRow == nil || toStr(versionRow["value"]) != "3" {
		probe.Close()
		return nil, apiErr("BACKUP_VERSION_UNSUPPORTED", "备份 schema_version 不受支持（需要 3）")
	}
	if _, err := probe.Exec("UPDATE vouchers SET attachment_path = replace(attachment_path, ?, ?) WHERE attachment_path LIKE ?", "attachments/"+oldID+"/", "attachments/"+newID+"/", "attachments/"+oldID+"/%"); err != nil {
		probe.Close()
		return nil, err
	}
	probe.Close()
	restored, err := os.ReadFile(probePath)
	if err != nil {
		return nil, err
	}
	newDBPath := filepath.Join(m.ledgersDir, newID+".db")
	if err := os.WriteFile(newDBPath, restored, 0o644); err != nil {
		return nil, err
	}
	prefix := "attachments/" + oldID + "/"
	for _, f := range zr.File {
		normalized := strings.ReplaceAll(f.Name, "\\", "/")
		if !strings.HasPrefix(normalized, prefix) || f.FileInfo().IsDir() {
			continue
		}
		relative := strings.TrimPrefix(normalized, prefix)
		target := filepath.Join(m.attachmentsDir, newID, filepath.FromSlash(relative))
		if err := os.MkdirAll(filepath.Dir(target), 0o755); err != nil {
			return nil, err
		}
		content, err := readZip(f)
		if err != nil {
			return nil, err
		}
		if err := os.WriteFile(target, content, 0o644); err != nil {
			return nil, err
		}
	}
	now := nowUTC()
	ledgerName := strings.TrimSpace(name)
	if ledgerName == "" {
		ledgerName = "恢复账套-" + newID[:8]
	}
	ledger := map[string]any{"id": newID, "name": ledgerName, "company_name": ledgerName, "created_at": now, "updated_at": now}
	list := m.readRegistry()
	list = append(list, ledger)
	if err := m.writeRegistry(list); err != nil {
		return nil, err
	}
	return ledger, nil
}

func attachmentDir(m *ledgerManager, ledgerID, period string, voucherID int64) string {
	return filepath.Join(m.attachmentsDir, ledgerID, period, fmt.Sprintf("%d", voucherID))
}

func attachmentContentType(name string) string {
	switch strings.ToLower(filepath.Ext(name)) {
	case ".png":
		return "image/png"
	case ".jpg", ".jpeg":
		return "image/jpeg"
	case ".webp":
		return "image/webp"
	case ".pdf":
		return "application/pdf"
	default:
		return "application/octet-stream"
	}
}

func listAttachments(db *sql.DB, m *ledgerManager, ledgerID string, voucherID int64) (map[string]any, error) {
	voucher, err := getVoucherSummary(db, voucherID)
	if err != nil {
		return nil, err
	}
	directory := attachmentDir(m, ledgerID, toStr(voucher["period"]), voucherID)
	var items []map[string]any
	entries, _ := os.ReadDir(directory)
	sort.Slice(entries, func(i, j int) bool { return entries[i].Name() < entries[j].Name() })
	for _, e := range entries {
		if e.IsDir() {
			continue
		}
		info, err := e.Info()
		if err != nil {
			continue
		}
		rel, _ := filepath.Rel(m.dataDir, filepath.Join(directory, e.Name()))
		items = append(items, map[string]any{"name": e.Name(), "relative_path": filepath.ToSlash(rel), "size_bytes": info.Size(), "content_type": attachmentContentType(e.Name())})
	}
	if items == nil {
		items = []map[string]any{}
	}
	var relDir any
	if len(items) > 0 {
		rel, _ := filepath.Rel(m.dataDir, directory)
		relDir = filepath.ToSlash(rel)
		_, err = db.Exec("UPDATE vouchers SET attachment_cnt = ?, attachment_path = ? WHERE id = ?", len(items), relDir, voucherID)
	} else {
		_, err = db.Exec("UPDATE vouchers SET attachment_cnt = 0, attachment_path = NULL WHERE id = ?", voucherID)
	}
	if err != nil {
		return nil, err
	}
	return map[string]any{"voucher_id": voucherID, "directory": relDir, "items": items}, nil
}

func saveAttachment(db *sql.DB, m *ledgerManager, ledgerID string, voucherID int64, filename string, data []byte) (map[string]any, error) {
	voucher, err := getVoucherSummary(db, voucherID)
	if err != nil {
		return nil, err
	}
	if toStr(voucher["status"]) != "DRAFT" {
		return nil, apiErrStatus(409, "VOUCHER_NOT_DRAFT", "仅草稿凭证可以增删附件")
	}
	if err := requireOpenPeriod(db, toStr(voucher["period"])); err != nil {
		return nil, err
	}
	name := filepath.Base(strings.TrimSpace(filename))
	ext := strings.ToLower(filepath.Ext(name))
	switch ext {
	case ".png", ".jpg", ".jpeg", ".webp", ".pdf":
	default:
		return nil, apiErr("ATTACHMENT_TYPE_NOT_ALLOWED", "仅支持 PNG、JPEG、WebP 图片或 PDF 附件")
	}
	directory := attachmentDir(m, ledgerID, toStr(voucher["period"]), voucherID)
	if err := os.MkdirAll(directory, 0o755); err != nil {
		return nil, err
	}
	target := filepath.Join(directory, name)
	if _, err := os.Stat(target); err == nil {
		base := strings.TrimSuffix(name, ext)
		stamp := strings.NewReplacer(":", "", "-", "", "T", "", "Z", "").Replace(time.Now().UTC().Format("2006-01-02T15:04:05Z"))
		target = filepath.Join(directory, base+"-"+stamp+ext)
	}
	if err := os.WriteFile(target, data, 0o644); err != nil {
		return nil, err
	}
	return listAttachments(db, m, ledgerID, voucherID)
}

func deleteAttachment(db *sql.DB, m *ledgerManager, ledgerID string, voucherID int64, filename string) error {
	voucher, err := getVoucherSummary(db, voucherID)
	if err != nil {
		return err
	}
	if toStr(voucher["status"]) != "DRAFT" {
		return apiErrStatus(409, "VOUCHER_NOT_DRAFT", "仅草稿凭证可以增删附件")
	}
	if err := requireOpenPeriod(db, toStr(voucher["period"])); err != nil {
		return err
	}
	target := filepath.Join(attachmentDir(m, ledgerID, toStr(voucher["period"]), voucherID), filepath.Base(filename))
	_ = os.Remove(target)
	_, err = listAttachments(db, m, ledgerID, voucherID)
	return err
}

func attachmentFile(m *ledgerManager, ledgerID string, voucherID int64, filename string) (string, error) {
	var period string
	// Caller resolves period from voucher; kept here for path-safety only.
	_ = period
	return filepath.Join(m.attachmentsDir, ledgerID, filepath.Base(filename)), nil
}
