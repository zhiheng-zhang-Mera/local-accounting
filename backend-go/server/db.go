package main

import (
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"sync"
	"time"

	"github.com/google/uuid"
	_ "modernc.org/sqlite"
)

type dbtx interface {
	Exec(query string, args ...any) (sql.Result, error)
	Query(query string, args ...any) (*sql.Rows, error)
	QueryRow(query string, args ...any) *sql.Row
}

func nowUTC() string { return time.Now().UTC().Format("2006-01-02T15:04:05Z") }

func toInt(v any) int64 {
	switch x := v.(type) {
	case bool:
		if x {
			return 1
		}
		return 0
	case int64:
		return x
	case int:
		return int64(x)
	case int32:
		return int64(x)
	case float64:
		return int64(x)
	case json.Number:
		n, _ := x.Int64()
		return n
	case []byte:
		var n int64
		fmt.Sscan(string(x), &n)
		return n
	case string:
		var n int64
		fmt.Sscan(x, &n)
		return n
	default:
		return 0
	}
}

func toStr(v any) string {
	switch x := v.(type) {
	case nil:
		return ""
	case string:
		return x
	case []byte:
		return string(x)
	default:
		return fmt.Sprint(x)
	}
}

func boolInt(v any) bool { return toInt(v) != 0 }

func queryMaps(q dbtx, query string, args ...any) ([]map[string]any, error) {
	rows, err := q.Query(query, args...)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	cols, err := rows.Columns()
	if err != nil {
		return nil, err
	}
	result := make([]map[string]any, 0)
	for rows.Next() {
		vals := make([]any, len(cols))
		ptrs := make([]any, len(cols))
		for i := range vals {
			ptrs[i] = &vals[i]
		}
		if err := rows.Scan(ptrs...); err != nil {
			return nil, err
		}
		item := make(map[string]any, len(cols))
		for i, col := range cols {
			if b, ok := vals[i].([]byte); ok {
				item[col] = string(b)
			} else {
				item[col] = vals[i]
			}
		}
		result = append(result, item)
	}
	return result, rows.Err()
}

func queryOne(q dbtx, query string, args ...any) (map[string]any, error) {
	items, err := queryMaps(q, query, args...)
	if err != nil {
		return nil, err
	}
	if len(items) == 0 {
		return nil, nil
	}
	return items[0], nil
}

func jsonText(v any) string {
	data, _ := json.Marshal(v)
	return string(data)
}

func insertAudit(q dbtx, action, entityType string, entityID any, period any, actor string, detail any) error {
	_, err := q.Exec(
		"INSERT INTO audit_logs(action, entity_type, entity_id, period, actor, detail) VALUES (?, ?, ?, ?, ?, ?)",
		action, entityType, fmt.Sprint(entityID), period, actor, jsonText(detail),
	)
	return err
}

func beginTx(db *sql.DB, fn func(*sql.Tx) error) error {
	tx, err := db.Begin()
	if err != nil {
		return err
	}
	if err := fn(tx); err != nil {
		_ = tx.Rollback()
		return err
	}
	return tx.Commit()
}

type ledgerManager struct {
	mu             sync.Mutex
	dataDir        string
	ledgersDir     string
	attachmentsDir string
	registryPath   string
	dbs            map[string]*sql.DB
	assets         fs.FS
}

func newLedgerManager(dataDir string, assets fs.FS) (*ledgerManager, error) {
	m := &ledgerManager{
		dataDir:        dataDir,
		ledgersDir:     filepath.Join(dataDir, "ledgers"),
		attachmentsDir: filepath.Join(dataDir, "attachments"),
		registryPath:   filepath.Join(dataDir, "ledgers", "registry.json"),
		dbs:            map[string]*sql.DB{},
		assets:         assets,
	}
	if err := os.MkdirAll(m.ledgersDir, 0o755); err != nil {
		return nil, err
	}
	if err := os.MkdirAll(m.attachmentsDir, 0o755); err != nil {
		return nil, err
	}
	if _, err := os.Stat(m.registryPath); errors.Is(err, os.ErrNotExist) {
		if err := m.writeRegistry([]map[string]any{}); err != nil {
			return nil, err
		}
	}
	return m, nil
}

func (m *ledgerManager) readRegistry() []map[string]any {
	data, err := os.ReadFile(m.registryPath)
	if err != nil {
		return []map[string]any{}
	}
	var list []map[string]any
	if json.Unmarshal(data, &list) != nil {
		return []map[string]any{}
	}
	return list
}

func (m *ledgerManager) writeRegistry(list []map[string]any) error {
	data, err := json.MarshalIndent(list, "", "  ")
	if err != nil {
		return err
	}
	tmp := m.registryPath + ".tmp"
	if err := os.WriteFile(tmp, data, 0o644); err != nil {
		return err
	}
	return os.Rename(tmp, m.registryPath)
}

func (m *ledgerManager) listLedgers() []map[string]any { return m.readRegistry() }

func (m *ledgerManager) getLedger(id string) (map[string]any, error) {
	for _, l := range m.readRegistry() {
		if toStr(l["id"]) == id {
			return l, nil
		}
	}
	return nil, apiErrStatus(404, "LEDGER_NOT_FOUND", "账套 %s 不存在", id)
}

func (m *ledgerManager) assetsSub(path string) (fs.FS, error) {
	return fs.Sub(m.assets, path)
}

func (m *ledgerManager) openDB(id string) (*sql.DB, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if db, ok := m.dbs[id]; ok {
		return db, nil
	}
	ledger, err := m.getLedger(id)
	if err != nil {
		return nil, err
	}
	_ = ledger
	path := filepath.Join(m.ledgersDir, id+".db")
	if _, err := os.Stat(path); err != nil {
		return nil, apiErrStatus(404, "LEDGER_NOT_FOUND", "账套数据库不存在")
	}
	db, err := sql.Open("sqlite", path)
	if err != nil {
		return nil, err
	}
	db.SetMaxOpenConns(1)
	for _, pragma := range []string{"PRAGMA foreign_keys = ON", "PRAGMA journal_mode = WAL", "PRAGMA busy_timeout = 5000"} {
		if _, err := db.Exec(pragma); err != nil {
			db.Close()
			return nil, err
		}
	}
	if _, err := db.Exec(inventoryOpeningSchema); err != nil {
		db.Close()
		return nil, fmt.Errorf("inventory schema init: %w", err)
	}
	m.dbs[id] = db
	return db, nil
}

func (m *ledgerManager) createLedger(name, companyName string) (map[string]any, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	id := uuid.NewString()
	now := nowUTC()
	if companyName == "" {
		companyName = name
	}
	ledger := map[string]any{"id": id, "name": name, "company_name": companyName, "created_at": now, "updated_at": now}
	if err := m.initLedgerFile(id); err != nil {
		return nil, err
	}
	list := m.readRegistry()
	list = append(list, ledger)
	if err := m.writeRegistry(list); err != nil {
		return nil, err
	}
	return ledger, nil
}

func (m *ledgerManager) updateLedger(id string, changes map[string]any) (map[string]any, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	list := m.readRegistry()
	for _, l := range list {
		if toStr(l["id"]) != id {
			continue
		}
		if v, ok := changes["name"].(string); ok && v != "" {
			l["name"] = v
		}
		if v, ok := changes["company_name"].(string); ok && v != "" {
			l["company_name"] = v
		}
		l["updated_at"] = nowUTC()
		if err := m.writeRegistry(list); err != nil {
			return nil, err
		}
		if db, ok := m.dbs[id]; ok {
			delete(m.dbs, id)
			_ = db.Close()
		}
		return l, nil
	}
	return nil, apiErrStatus(404, "LEDGER_NOT_FOUND", "账套 %s 不存在", id)
}

func (m *ledgerManager) initLedgerFile(id string) error {
	path := filepath.Join(m.ledgersDir, id+".db")
	db, err := sql.Open("sqlite", path)
	if err != nil {
		return err
	}
	defer db.Close()
	db.SetMaxOpenConns(1)
	schemaFS, err := fs.Sub(m.assets, "contracts")
	if err != nil {
		return err
	}
	schema, err := fs.ReadFile(schemaFS, "schema.sql")
	if err != nil {
		return err
	}
	if _, err := db.Exec(string(schema)); err != nil {
		return fmt.Errorf("schema init: %w", err)
	}
	seedsFS, err := fs.Sub(m.assets, "seeds")
	if err != nil {
		return err
	}
	var accountsDoc struct {
		Accounts []map[string]any `json:"accounts"`
	}
	data, err := fs.ReadFile(seedsFS, "small_biz_accounts.json")
	if err != nil {
		return err
	}
	if err := json.Unmarshal(data, &accountsDoc); err != nil {
		return err
	}
	byCode := map[string]map[string]any{}
	for _, a := range accountsDoc.Accounts {
		byCode[toStr(a["code"])] = a
	}
	depth := func(a map[string]any) int {
		d := 0
		p := a["parent_code"]
		for p != nil {
			code := toStr(p)
			if code == "" {
				break
			}
			d++
			parent := byCode[code]
			if parent == nil {
				break
			}
			p = parent["parent_code"]
		}
		return d
	}
	sort.SliceStable(accountsDoc.Accounts, func(i, j int) bool {
		di, dj := depth(accountsDoc.Accounts[i]), depth(accountsDoc.Accounts[j])
		if di != dj {
			return di < dj
		}
		return toStr(accountsDoc.Accounts[i]["code"]) < toStr(accountsDoc.Accounts[j]["code"])
	})
	tx, err := db.Begin()
	if err != nil {
		return err
	}
	for _, a := range accountsDoc.Accounts {
		aux, _ := json.Marshal(a["aux_types"])
		if _, err := tx.Exec(
			"INSERT INTO accounts(code,name,parent_code,category,direction,is_leaf,aux_types,is_active) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(code) DO NOTHING",
			toStr(a["code"]), toStr(a["name"]), nullableString(a["parent_code"]), toStr(a["category"]), toInt(a["direction"]), toInt(a["is_leaf"]), string(aux), toInt(a["is_active"]),
		); err != nil {
			_ = tx.Rollback()
			return err
		}
	}
	var cashDoc struct {
		Items []map[string]any `json:"items"`
	}
	data, err = fs.ReadFile(seedsFS, "cash_flow_items.json")
	if err != nil {
		_ = tx.Rollback()
		return err
	}
	if err := json.Unmarshal(data, &cashDoc); err != nil {
		_ = tx.Rollback()
		return err
	}
	for _, item := range cashDoc.Items {
		if _, err := tx.Exec(
			"INSERT INTO cash_flow_items(code,name,category,direction,sort_order) VALUES(?,?,?,?,?) ON CONFLICT(code) DO NOTHING",
			toStr(item["code"]), toStr(item["name"]), toStr(item["category"]), toInt(item["direction"]), toInt(item["sort_order"]),
		); err != nil {
			_ = tx.Rollback()
			return err
		}
	}
	if err := tx.Commit(); err != nil {
		return err
	}
	return nil
}

func nullableString(v any) any {
	if v == nil {
		return nil
	}
	if s := toStr(v); s != "" {
		return s
	}
	return nil
}

func (m *ledgerManager) closeAll() {
	m.mu.Lock()
	defer m.mu.Unlock()
	for _, db := range m.dbs {
		_, _ = db.Exec("PRAGMA wal_checkpoint(TRUNCATE)")
		_ = db.Close()
	}
	m.dbs = map[string]*sql.DB{}
}

func isPeriod(s string) bool {
	if len(s) != 7 || s[4] != '-' {
		return false
	}
	for i, c := range s {
		if i == 4 {
			continue
		}
		if c < '0' || c > '9' {
			return false
		}
	}
	y := int(toInt(s[:4]))
	mo := int(toInt(s[5:7]))
	return y >= 2000 && y <= 9999 && mo >= 1 && mo <= 12
}

func requiresLedgerID(path string) (string, bool) {
	parts := strings.Split(strings.Trim(path, "/"), "/")
	if len(parts) >= 3 && parts[0] == "api" && parts[1] == "v1" && parts[2] == "ledgers" && len(parts) >= 4 {
		return parts[3], true
	}
	return "", false
}

func stripCopySuffix(name string) string {
	trimmed := strings.TrimSpace(name)
	marker := "-副本-"
	index := strings.LastIndex(trimmed, marker)
	if index < 0 || index+len(marker) >= len(trimmed) {
		return trimmed
	}
	digits := trimmed[index+len(marker):]
	for _, c := range digits {
		if c < '0' || c > '9' {
			return trimmed
		}
	}
	base := strings.TrimSpace(trimmed[:index])
	if base == "" {
		return trimmed
	}
	return base
}

func nextCopyName(base string, existing map[string]bool) string {
	for n := 1; ; n++ {
		candidate := fmt.Sprintf("%s-副本-%d", base, n)
		if !existing[candidate] {
			return candidate
		}
	}
}

func copyDirectory(source, target string) error {
	info, err := os.Stat(source)
	if errors.Is(err, os.ErrNotExist) {
		return nil
	}
	if err != nil {
		return err
	}
	if !info.IsDir() {
		return nil
	}
	return filepath.WalkDir(source, func(path string, entry fs.DirEntry, walkErr error) error {
		if walkErr != nil {
			return walkErr
		}
		rel, err := filepath.Rel(source, path)
		if err != nil {
			return err
		}
		destination := filepath.Join(target, rel)
		if entry.IsDir() {
			return os.MkdirAll(destination, 0o755)
		}
		in, err := os.Open(path)
		if err != nil {
			return err
		}
		defer in.Close()
		out, err := os.Create(destination)
		if err != nil {
			return err
		}
		if _, err := io.Copy(out, in); err != nil {
			out.Close()
			return err
		}
		return out.Close()
	})
}

// copyLedger makes a complete point-in-time copy: SQLite snapshot, attachments,
// customers, vouchers, opening balances, audit data and reports all come from the
// same source database. The new ledger gets an independent UUID and attachment path.
func (m *ledgerManager) copyLedger(sourceID string) (map[string]any, error) {
	source, err := m.getLedger(sourceID)
	if err != nil {
		return nil, err
	}
	sourceDB, err := m.openDB(sourceID)
	if err != nil {
		return nil, err
	}
	m.mu.Lock()
	defer m.mu.Unlock()

	registry := m.readRegistry()
	newID := uuid.NewString()
	existingNames := map[string]bool{}
	for _, row := range registry {
		existingNames[toStr(row["name"])] = true
	}
	base := stripCopySuffix(toStr(source["name"]))
	newName := nextCopyName(base, existingNames)
	newDBPath := filepath.Join(m.ledgersDir, newID+".db")
	newAttachmentDir := filepath.Join(m.attachmentsDir, newID)
	cleanup := func() {
		for _, suffix := range []string{"", "-wal", "-shm"} {
			_ = os.Remove(newDBPath + suffix)
		}
		_ = os.RemoveAll(newAttachmentDir)
	}

	// VACUUM INTO creates a transactionally consistent standalone snapshot even while
	// the source ledger has WAL pages.
	quoted := strings.ReplaceAll(newDBPath, "'", "''")
	if _, err := sourceDB.Exec("VACUUM INTO '" + quoted + "'"); err != nil {
		cleanup()
		return nil, fmt.Errorf("复制账套数据库失败：%w", err)
	}
	copyDB, err := sql.Open("sqlite", newDBPath)
	if err != nil {
		cleanup()
		return nil, err
	}
	copyDB.SetMaxOpenConns(1)
	_, updateErr := copyDB.Exec(
		"UPDATE vouchers SET attachment_path = replace(attachment_path, ?, ?) WHERE attachment_path LIKE ?",
		"attachments/"+sourceID+"/", "attachments/"+newID+"/", "attachments/"+sourceID+"/%",
	)
	closeErr := copyDB.Close()
	if updateErr != nil {
		cleanup()
		return nil, updateErr
	}
	if closeErr != nil {
		cleanup()
		return nil, closeErr
	}
	if err := copyDirectory(filepath.Join(m.attachmentsDir, sourceID), newAttachmentDir); err != nil {
		cleanup()
		return nil, fmt.Errorf("复制账套附件失败：%w", err)
	}
	now := nowUTC()
	ledger := map[string]any{
		"id": newID, "name": newName, "company_name": toStr(source["company_name"]),
		"created_at": now, "updated_at": now,
	}
	registry = append(registry, ledger)
	if err := m.writeRegistry(registry); err != nil {
		cleanup()
		return nil, err
	}
	return ledger, nil
}
