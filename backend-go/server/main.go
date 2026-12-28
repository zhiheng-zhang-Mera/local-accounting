package main

import (
	"context"
	"database/sql"
	"embed"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"io/fs"
	"mime"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"syscall"
	"time"
)

const apiVersion = "1.1.0"
const schemaVersion = "3"
const serverVersion = "3.1.0-purego"

//go:embed all:embedded
var embeddedFiles embed.FS

var assetsFS fs.FS

type appServer struct {
	manager  *ledgerManager
	sessions *browserSessionManager
}

type apiHandler func(http.ResponseWriter, *http.Request) error

func (a *appServer) h(fn apiHandler) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		if err := fn(w, r); err != nil {
			var maxErr *http.MaxBytesError
			if errors.As(err, &maxErr) {
				writeAPIError(w, apiErrStatus(413, "REQUEST_TOO_LARGE", "请求体过大"))
				return
			}
			writeAPIError(w, err)
		}
	}
}

func queryInt(r *http.Request, key string, fallback int) int {
	v := r.URL.Query().Get(key)
	if v == "" {
		return fallback
	}
	n, err := strconv.Atoi(v)
	if err != nil {
		return fallback
	}
	return n
}

func queryBool(r *http.Request, key string, fallback bool) bool {
	v := r.URL.Query().Get(key)
	if v == "" {
		return fallback
	}
	return v == "1" || strings.EqualFold(v, "true") || strings.EqualFold(v, "yes")
}

func queryIntPtr(r *http.Request, key string) *int {
	v := r.URL.Query().Get(key)
	if v == "" {
		return nil
	}
	n, err := strconv.Atoi(v)
	if err != nil {
		return nil
	}
	return &n
}

func queryInt64Ptr(r *http.Request, key string) *int64 {
	v := r.URL.Query().Get(key)
	if v == "" {
		return nil
	}
	n, err := strconv.ParseInt(v, 10, 64)
	if err != nil {
		return nil
	}
	return &n
}

func queryStrPtr(r *http.Request, key string) *string {
	v := r.URL.Query().Get(key)
	if v == "" {
		return nil
	}
	return &v
}

func readJSONMap(r *http.Request) (map[string]any, error) {
	decoder := json.NewDecoder(io.LimitReader(r.Body, 20*1024*1024))
	decoder.UseNumber()
	var out map[string]any
	if err := decoder.Decode(&out); err != nil {
		return nil, apiErr("VALIDATION_ERROR", "请求正文不是有效 JSON")
	}
	return out, nil
}

func pathInt(r *http.Request, key string) (int64, error) {
	value := r.PathValue(key)
	n, err := strconv.ParseInt(value, 10, 64)
	if err != nil {
		return 0, apiErr("VALIDATION_ERROR", "路径参数 %s 必须为整数", key)
	}
	return n, nil
}

func contentDisposition(filename string) string {
	return "attachment; filename*=UTF-8''" + url.PathEscape(filename)
}

func writeBinary(w http.ResponseWriter, contentType, filename string, data []byte) {
	w.Header().Set("Content-Type", contentType)
	w.Header().Set("Content-Disposition", contentDisposition(filename))
	w.Header().Set("Content-Length", strconv.Itoa(len(data)))
	w.WriteHeader(http.StatusOK)
	_, _ = w.Write(data)
}

func (a *appServer) db(r *http.Request) (*sql.DB, string, error) {
	id := r.PathValue("id")
	db, err := a.manager.openDB(id)
	if err != nil {
		return nil, "", err
	}
	return db, id, nil
}

func (a *appServer) multipartFile(r *http.Request, field string) (string, []byte, error) {
	if err := r.ParseMultipartForm(64 << 20); err != nil {
		return "", nil, apiErrStatus(422, "VALIDATION_ERROR", "上传内容不是有效的 multipart 表单")
	}
	file, header, err := r.FormFile(field)
	if err != nil {
		return "", nil, apiErrStatus(422, "VALIDATION_ERROR", "缺少上传文件字段 %s", field)
	}
	defer file.Close()
	data, err := io.ReadAll(io.LimitReader(file, 200*1024*1024+1))
	if err != nil {
		return "", nil, err
	}
	if len(data) > 200*1024*1024 {
		return "", nil, apiErrStatus(413, "FILE_TOO_LARGE", "上传文件过大")
	}
	return header.Filename, data, nil
}

func (a *appServer) routes() http.Handler {
	mux := http.NewServeMux()
	// health and session lifecycle
	mux.HandleFunc("GET /api/v1/health", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, 200, map[string]any{"status": "ok", "service": "local-accounting", "api_version": apiVersion, "schema_version": schemaVersion})
	})
	mux.HandleFunc("GET /api/v1/session/status", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, 200, map[string]any{"active_pages": a.sessions.activeCount(), "heartbeat_seconds": sessionHeartbeatSeconds, "ttl_seconds": sessionTTLSeconds, "grace_seconds": sessionGraceSeconds})
	})
	mux.HandleFunc("POST /api/v1/session/hello", func(w http.ResponseWriter, r *http.Request) {
		payload, _ := readJSONMap(r)
		a.sessions.hello(toStr(payload["client_id"]))
		writeJSON(w, 200, map[string]any{"ok": true, "heartbeat_seconds": sessionHeartbeatSeconds, "ttl_seconds": sessionTTLSeconds, "grace_seconds": sessionGraceSeconds})
	})
	mux.HandleFunc("POST /api/v1/session/heartbeat", func(w http.ResponseWriter, r *http.Request) {
		payload, _ := readJSONMap(r)
		a.sessions.heartbeat(toStr(payload["client_id"]))
		writeJSON(w, 200, map[string]any{"ok": true, "active_pages": a.sessions.activeCount()})
	})
	mux.HandleFunc("POST /api/v1/session/leave", func(w http.ResponseWriter, r *http.Request) {
		payload, _ := readJSONMap(r)
		a.sessions.leave(toStr(payload["client_id"]))
		writeJSON(w, 200, map[string]any{"ok": true, "active_pages": a.sessions.activeCount()})
	})

	mux.HandleFunc("GET /api/v1/ledgers/{id}/field-suggestions/{field}", a.h(a.suggestFieldValues))
	a.registerInventoryRoutes(mux)

	// ledgers
	mux.HandleFunc("GET /api/v1/ledgers", a.h(func(w http.ResponseWriter, r *http.Request) error {
		writeJSON(w, 200, a.manager.listLedgers())
		return nil
	}))
	mux.HandleFunc("POST /api/v1/ledgers", a.h(func(w http.ResponseWriter, r *http.Request) error {
		payload, err := readJSONMap(r)
		if err != nil {
			return err
		}
		name := strings.TrimSpace(toStr(payload["name"]))
		if name == "" {
			return apiErr("VALIDATION_ERROR", "账套名称不能为空")
		}
		ledger, err := a.manager.createLedger(name, strings.TrimSpace(toStr(payload["company_name"])))
		if err != nil {
			return err
		}
		writeJSON(w, 201, ledger)
		return nil
	}))
	mux.HandleFunc("POST /api/v1/ledgers/restore", a.h(func(w http.ResponseWriter, r *http.Request) error {
		if err := r.ParseMultipartForm(220 << 20); err != nil {
			return apiErr("BACKUP_INVALID", "上传的备份请求无效")
		}
		file, header, err := r.FormFile("file")
		if err != nil {
			return apiErr("BACKUP_INVALID", "缺少备份 ZIP 文件")
		}
		defer file.Close()
		data, err := io.ReadAll(io.LimitReader(file, 200*1024*1024+1))
		if err != nil {
			return err
		}
		if len(data) > 200*1024*1024 {
			return apiErr("BACKUP_INVALID", "备份文件不能超过 200 MB")
		}
		_ = header
		ledger, err := restoreBackupZip(a.manager, data, r.FormValue("name"))
		if err != nil {
			return err
		}
		writeJSON(w, 201, ledger)
		return nil
	}))
	mux.HandleFunc("GET /api/v1/ledgers/{id}", a.h(func(w http.ResponseWriter, r *http.Request) error {
		ledger, err := a.manager.getLedger(r.PathValue("id"))
		if err != nil {
			return err
		}
		writeJSON(w, 200, ledger)
		return nil
	}))
	mux.HandleFunc("PATCH /api/v1/ledgers/{id}", a.h(func(w http.ResponseWriter, r *http.Request) error {
		payload, err := readJSONMap(r)
		if err != nil {
			return err
		}
		ledger, err := a.manager.updateLedger(r.PathValue("id"), payload)
		if err != nil {
			return err
		}
		writeJSON(w, 200, ledger)
		return nil
	}))
	mux.HandleFunc("POST /api/v1/ledgers/{id}/copy", a.h(func(w http.ResponseWriter, r *http.Request) error {
		ledger, err := a.manager.copyLedger(r.PathValue("id"))
		if err != nil {
			return err
		}
		writeJSON(w, 201, ledger)
		return nil
	}))

	// accounts
	mux.HandleFunc("GET /api/v1/ledgers/{id}/accounts", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		items, err := listAccounts(db, r.URL.Query().Get("category"), queryBool(r, "active_only", true))
		if err != nil {
			return err
		}
		writeJSON(w, 200, items)
		return nil
	}))
	mux.HandleFunc("POST /api/v1/ledgers/{id}/accounts", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		payload, err := readJSONMap(r)
		if err != nil {
			return err
		}
		item, err := createAccount(db, payload)
		if err != nil {
			return err
		}
		writeJSON(w, 201, item)
		return nil
	}))
	mux.HandleFunc("GET /api/v1/ledgers/{id}/accounts/export", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		data, err := exportAccountsXlsx(db)
		if err != nil {
			return err
		}
		writeBinary(w, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "会计科目.xlsx", data)
		return nil
	}))
	mux.HandleFunc("POST /api/v1/ledgers/{id}/accounts/import", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		_, data, err := a.multipartFile(r, "file")
		if err != nil {
			return err
		}
		result, err := importAccountsXlsx(db, data)
		if err != nil {
			return err
		}
		writeJSON(w, 200, result)
		return nil
	}))
	mux.HandleFunc("GET /api/v1/ledgers/{id}/accounts/{code}", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		item, err := getAccount(db, r.PathValue("code"))
		if err != nil {
			return err
		}
		writeJSON(w, 200, item)
		return nil
	}))
	mux.HandleFunc("PATCH /api/v1/ledgers/{id}/accounts/{code}", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		payload, err := readJSONMap(r)
		if err != nil {
			return err
		}
		item, err := updateAccount(db, r.PathValue("code"), payload)
		if err != nil {
			return err
		}
		writeJSON(w, 200, item)
		return nil
	}))

	// auxiliary items
	mux.HandleFunc("GET /api/v1/ledgers/{id}/aux-items", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		items, err := listAuxItems(db, r.URL.Query().Get("aux_type"), queryBool(r, "active_only", true))
		if err != nil {
			return err
		}
		writeJSON(w, 200, items)
		return nil
	}))
	mux.HandleFunc("POST /api/v1/ledgers/{id}/aux-items", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		payload, err := readJSONMap(r)
		if err != nil {
			return err
		}
		item, err := createAuxItem(db, payload)
		if err != nil {
			return err
		}
		writeJSON(w, 201, item)
		return nil
	}))
	mux.HandleFunc("PATCH /api/v1/ledgers/{id}/aux-items/{auxId}", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		id, err := pathInt(r, "auxId")
		if err != nil {
			return err
		}
		payload, err := readJSONMap(r)
		if err != nil {
			return err
		}
		item, err := updateAuxItem(db, id, payload)
		if err != nil {
			return err
		}
		writeJSON(w, 200, item)
		return nil
	}))

	// opening balances
	mux.HandleFunc("GET /api/v1/ledgers/{id}/opening-balances", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		year := queryInt(r, "fiscal_year", time.Now().Year())
		view, err := getOpeningBalances(db, year)
		if err != nil {
			return err
		}
		writeJSON(w, 200, view)
		return nil
	}))
	mux.HandleFunc("PUT /api/v1/ledgers/{id}/opening-balances", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		payload, err := readJSONMap(r)
		if err != nil {
			return err
		}
		view, err := replaceOpeningBalances(db, db, payload)
		if err != nil {
			return err
		}
		writeJSON(w, 200, view)
		return nil
	}))
	mux.HandleFunc("GET /api/v1/ledgers/{id}/opening-balances/monthly", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		view, err := getMonthlyOpening(db, r.URL.Query().Get("period"))
		if err != nil {
			return err
		}
		writeJSON(w, 200, view)
		return nil
	}))
	mux.HandleFunc("POST /api/v1/ledgers/{id}/opening-balances/monthly/rebuild", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		payload, err := readJSONMap(r)
		if err != nil {
			return err
		}
		view, err := rebuildMonthlyOpening(db, toStr(payload["period"]))
		if err != nil {
			return err
		}
		writeJSON(w, 200, view)
		return nil
	}))

	// periods and closing
	mux.HandleFunc("GET /api/v1/ledgers/{id}/periods", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		items, err := listPeriods(db)
		if err != nil {
			return err
		}
		writeJSON(w, 200, items)
		return nil
	}))
	mux.HandleFunc("POST /api/v1/ledgers/{id}/periods/{period}/carry-forward-profit", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		payload, _ := readJSONMap(r)
		result, err := carryForwardProfit(db, r.PathValue("period"), payload)
		if err != nil {
			return err
		}
		writeJSON(w, 201, result)
		return nil
	}))
	mux.HandleFunc("POST /api/v1/ledgers/{id}/periods/{period}/close", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		payload, _ := readJSONMap(r)
		actor := toStr(payload["actor"])
		if actor == "" {
			actor = "system"
		}
		result, err := closePeriod(db, r.PathValue("period"), actor)
		if err != nil {
			return err
		}
		writeJSON(w, 200, result)
		return nil
	}))
	mux.HandleFunc("POST /api/v1/ledgers/{id}/periods/{period}/reopen", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		payload, _ := readJSONMap(r)
		actor := toStr(payload["actor"])
		if actor == "" {
			actor = "system"
		}
		result, err := reopenPeriod(db, r.PathValue("period"), actor)
		if err != nil {
			return err
		}
		writeJSON(w, 200, result)
		return nil
	}))
	mux.HandleFunc("GET /api/v1/ledgers/{id}/cash-flow-items", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		items, err := queryMaps(db, "SELECT code,name,category,direction,sort_order FROM cash_flow_items ORDER BY sort_order")
		if err != nil {
			return err
		}
		writeJSON(w, 200, items)
		return nil
	}))

	// vouchers
	mux.HandleFunc("GET /api/v1/ledgers/{id}/vouchers/next-number", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		period, word := r.URL.Query().Get("period"), r.URL.Query().Get("voucher_word")
		if err := requirePeriod(period); err != nil {
			return err
		}
		if word == "" {
			word = "记"
		}
		row, err := queryOne(db, "SELECT COALESCE(MAX(voucher_no),0)+1 AS next_no FROM vouchers WHERE period=? AND voucher_word=?", period, word)
		if err != nil {
			return err
		}
		writeJSON(w, 200, map[string]any{"period": period, "voucher_word": word, "voucher_no": toInt(row["next_no"])})
		return nil
	}))
	mux.HandleFunc("GET /api/v1/ledgers/{id}/vouchers/export", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		period := r.URL.Query().Get("period")
		data, err := exportVouchersXlsx(db, period, r.URL.Query().Get("status"))
		if err != nil {
			return err
		}
		writeBinary(w, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "凭证分录-"+period+".xlsx", data)
		return nil
	}))
	mux.HandleFunc("POST /api/v1/ledgers/{id}/vouchers/import", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		_, data, err := a.multipartFile(r, "file")
		if err != nil {
			return err
		}
		result, err := importVouchersXlsx(db, data)
		if err != nil {
			return err
		}
		writeJSON(w, 201, result)
		return nil
	}))
	mux.HandleFunc("GET /api/v1/ledgers/{id}/vouchers", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		page, size := queryInt(r, "page", 1), queryInt(r, "page_size", 50)
		if page < 1 {
			page = 1
		}
		if size < 1 || size > 500 {
			size = 50
		}
		result, err := listVouchers(db, r.URL.Query().Get("period"), r.URL.Query().Get("status"), r.URL.Query().Get("voucher_word"), r.URL.Query().Get("keyword"), page, size)
		if err != nil {
			return err
		}
		writeJSON(w, 200, result)
		return nil
	}))
	mux.HandleFunc("POST /api/v1/ledgers/{id}/vouchers", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		payload, err := readJSONMap(r)
		if err != nil {
			return err
		}
		item, err := createVoucher(db, payload, "MANUAL", "")
		if err != nil {
			return err
		}
		writeJSON(w, 201, item)
		return nil
	}))
	mux.HandleFunc("GET /api/v1/ledgers/{id}/vouchers/{voucherId}", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		id, err := pathInt(r, "voucherId")
		if err != nil {
			return err
		}
		item, err := getVoucher(db, id)
		if err != nil {
			return err
		}
		writeJSON(w, 200, item)
		return nil
	}))
	mux.HandleFunc("PUT /api/v1/ledgers/{id}/vouchers/{voucherId}", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		id, err := pathInt(r, "voucherId")
		if err != nil {
			return err
		}
		payload, err := readJSONMap(r)
		if err != nil {
			return err
		}
		item, err := updateVoucher(db, id, payload)
		if err != nil {
			return err
		}
		writeJSON(w, 200, item)
		return nil
	}))
	mux.HandleFunc("DELETE /api/v1/ledgers/{id}/vouchers/{voucherId}", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		id, err := pathInt(r, "voucherId")
		if err != nil {
			return err
		}
		if err := deleteVoucher(db, id, "system"); err != nil {
			return err
		}
		w.WriteHeader(204)
		return nil
	}))
	for _, action := range []string{"audit", "unaudit", "post"} {
		action := action
		mux.HandleFunc("POST /api/v1/ledgers/{id}/vouchers/{voucherId}/"+action, a.h(func(w http.ResponseWriter, r *http.Request) error {
			db, _, err := a.db(r)
			if err != nil {
				return err
			}
			id, err := pathInt(r, "voucherId")
			if err != nil {
				return err
			}
			payload, _ := readJSONMap(r)
			actor := toStr(payload["actor"])
			var item map[string]any
			switch action {
			case "audit":
				item, err = auditVoucher(db, id, actor)
			case "unaudit":
				item, err = unauditVoucher(db, id, actor)
			case "post":
				item, err = postVoucher(db, id, actor)
			}
			if err != nil {
				return err
			}
			writeJSON(w, 200, item)
			return nil
		}))
	}
	mux.HandleFunc("POST /api/v1/ledgers/{id}/vouchers/{voucherId}/reverse", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		id, err := pathInt(r, "voucherId")
		if err != nil {
			return err
		}
		payload, err := readJSONMap(r)
		if err != nil {
			return err
		}
		item, err := reverseVoucher(db, id, payload)
		if err != nil {
			return err
		}
		writeJSON(w, 201, item)
		return nil
	}))
	mux.HandleFunc("GET /api/v1/ledgers/{id}/vouchers/{voucherId}/attachments", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, ledgerID, err := a.db(r)
		if err != nil {
			return err
		}
		id, err := pathInt(r, "voucherId")
		if err != nil {
			return err
		}
		result, err := listAttachments(db, a.manager, ledgerID, id)
		if err != nil {
			return err
		}
		writeJSON(w, 200, result)
		return nil
	}))
	mux.HandleFunc("POST /api/v1/ledgers/{id}/vouchers/{voucherId}/attachments", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, ledgerID, err := a.db(r)
		if err != nil {
			return err
		}
		id, err := pathInt(r, "voucherId")
		if err != nil {
			return err
		}
		filename, data, err := a.multipartFile(r, "file")
		if err != nil {
			return err
		}
		result, err := saveAttachment(db, a.manager, ledgerID, id, filename, data)
		if err != nil {
			return err
		}
		writeJSON(w, 201, result)
		return nil
	}))
	mux.HandleFunc("GET /api/v1/ledgers/{id}/vouchers/{voucherId}/attachments/{name}", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, ledgerID, err := a.db(r)
		if err != nil {
			return err
		}
		id, err := pathInt(r, "voucherId")
		if err != nil {
			return err
		}
		voucher, err := getVoucherSummary(db, id)
		if err != nil {
			return err
		}
		name := filepath.Base(r.PathValue("name"))
		target := filepath.Join(attachmentDir(a.manager, ledgerID, toStr(voucher["period"]), id), name)
		data, err := os.ReadFile(target)
		if err != nil {
			return apiErrStatus(404, "ATTACHMENT_NOT_FOUND", "附件不存在")
		}
		w.Header().Set("Content-Type", attachmentContentType(name))
		w.Header().Set("Content-Disposition", "inline; filename*=UTF-8''"+url.PathEscape(name))
		_, _ = w.Write(data)
		return nil
	}))
	mux.HandleFunc("DELETE /api/v1/ledgers/{id}/vouchers/{voucherId}/attachments/{name}", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, ledgerID, err := a.db(r)
		if err != nil {
			return err
		}
		id, err := pathInt(r, "voucherId")
		if err != nil {
			return err
		}
		if err := deleteAttachment(db, a.manager, ledgerID, id, r.PathValue("name")); err != nil {
			return err
		}
		w.WriteHeader(204)
		return nil
	}))

	// templates
	mux.HandleFunc("GET /api/v1/ledgers/{id}/voucher-templates", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		items, err := listTemplates(db)
		if err != nil {
			return err
		}
		writeJSON(w, 200, items)
		return nil
	}))
	mux.HandleFunc("POST /api/v1/ledgers/{id}/voucher-templates", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		payload, err := readJSONMap(r)
		if err != nil {
			return err
		}
		item, err := createTemplate(db, payload)
		if err != nil {
			return err
		}
		writeJSON(w, 201, item)
		return nil
	}))
	mux.HandleFunc("GET /api/v1/ledgers/{id}/voucher-templates/{templateId}", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		id, err := pathInt(r, "templateId")
		if err != nil {
			return err
		}
		item, err := templateResponse(db, id)
		if err != nil {
			return err
		}
		writeJSON(w, 200, item)
		return nil
	}))
	mux.HandleFunc("PUT /api/v1/ledgers/{id}/voucher-templates/{templateId}", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		id, err := pathInt(r, "templateId")
		if err != nil {
			return err
		}
		payload, err := readJSONMap(r)
		if err != nil {
			return err
		}
		item, err := updateTemplate(db, id, payload)
		if err != nil {
			return err
		}
		writeJSON(w, 200, item)
		return nil
	}))
	mux.HandleFunc("DELETE /api/v1/ledgers/{id}/voucher-templates/{templateId}", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		id, err := pathInt(r, "templateId")
		if err != nil {
			return err
		}
		if err := deleteTemplate(db, id); err != nil {
			return err
		}
		w.WriteHeader(204)
		return nil
	}))

	// reports
	reportIDs := map[string]string{"balance-sheet": "balance_sheet", "income-statement": "income_statement", "cash-flow-statement": "cash_flow_statement"}
	for pathName, reportID := range reportIDs {
		pathName, reportID := pathName, reportID
		mux.HandleFunc("GET /api/v1/ledgers/{id}/reports/"+pathName, a.h(func(w http.ResponseWriter, r *http.Request) error {
			db, _, err := a.db(r)
			if err != nil {
				return err
			}
			result, err := getReport(db, reportID, r.URL.Query().Get("period"))
			if err != nil {
				return err
			}
			writeJSON(w, 200, result)
			return nil
		}))
	}
	mux.HandleFunc("GET /api/v1/ledgers/{id}/reports/{reportType}/export", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		reportID := strings.ReplaceAll(r.PathValue("reportType"), "-", "_")
		if reportID != "balance_sheet" && reportID != "income_statement" && reportID != "cash_flow_statement" {
			return apiErrStatus(404, "REPORT_NOT_FOUND", "报表 %s 不存在", r.PathValue("reportType"))
		}
		period := r.URL.Query().Get("period")
		data, err := exportReportXlsx(db, reportID, period)
		if err != nil {
			return err
		}
		writeBinary(w, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "report-"+period+".xlsx", data)
		return nil
	}))

	// books
	mux.HandleFunc("GET /api/v1/ledgers/{id}/books/account-balances", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		page, size := queryInt(r, "page", 1), queryInt(r, "page_size", 100)
		if page < 1 {
			page = 1
		}
		if size < 1 || size > 500 {
			size = 100
		}
		result, err := accountBalances(db, r.URL.Query().Get("period"), queryBool(r, "include_zero", false), page, size)
		if err != nil {
			return err
		}
		writeJSON(w, 200, result)
		return nil
	}))
	mux.HandleFunc("GET /api/v1/ledgers/{id}/books/general-ledger", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		result, err := generalLedger(db, r.URL.Query().Get("account_code"), r.URL.Query().Get("from_period"), r.URL.Query().Get("to_period"))
		if err != nil {
			return err
		}
		writeJSON(w, 200, result)
		return nil
	}))
	mux.HandleFunc("GET /api/v1/ledgers/{id}/books/detail-ledger", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		page, size := queryInt(r, "page", 1), queryInt(r, "page_size", 50)
		if page < 1 {
			page = 1
		}
		if size < 1 || size > 500 {
			size = 50
		}
		result, err := detailLedger(db, r.URL.Query().Get("account_code"), r.URL.Query().Get("period"), nil, page, size)
		if err != nil {
			return err
		}
		writeJSON(w, 200, result)
		return nil
	}))
	mux.HandleFunc("GET /api/v1/ledgers/{id}/books/journal", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		page, size := queryInt(r, "page", 1), queryInt(r, "page_size", 50)
		if page < 1 {
			page = 1
		}
		if size < 1 || size > 500 {
			size = 50
		}
		result, err := journal(db, r.URL.Query().Get("period"), page, size)
		if err != nil {
			return err
		}
		writeJSON(w, 200, result)
		return nil
	}))
	mux.HandleFunc("GET /api/v1/ledgers/{id}/books/aux-balances", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		page, size := queryInt(r, "page", 1), queryInt(r, "page_size", 50)
		if page < 1 {
			page = 1
		}
		if size < 1 || size > 500 {
			size = 50
		}
		result, err := auxBalances(db, r.URL.Query().Get("period"), r.URL.Query().Get("aux_type"), r.URL.Query().Get("account_code"), queryBool(r, "include_zero", false), page, size)
		if err != nil {
			return err
		}
		writeJSON(w, 200, result)
		return nil
	}))
	mux.HandleFunc("GET /api/v1/ledgers/{id}/books/aux-detail", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		auxID, err := strconv.ParseInt(r.URL.Query().Get("aux_item_id"), 10, 64)
		if err != nil {
			return apiErr("VALIDATION_ERROR", "aux_item_id 必须为整数")
		}
		page, size := queryInt(r, "page", 1), queryInt(r, "page_size", 50)
		if page < 1 {
			page = 1
		}
		if size < 1 || size > 500 {
			size = 50
		}
		result, err := detailLedger(db, r.URL.Query().Get("account_code"), r.URL.Query().Get("period"), auxID, page, size)
		if err != nil {
			return err
		}
		writeJSON(w, 200, result)
		return nil
	}))

	a.registerCustomerRoutes(mux)
	a.registerBankRoutes(mux)
	a.registerExportAndOpsRoutes(mux)

	// static frontend and JSON 404s for API
	distFS, _ := fs.Sub(assetsFS, "frontend/dist")
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		if strings.HasPrefix(r.URL.Path, "/api/") {
			writeAPIError(w, apiErrStatus(404, "NOT_FOUND", "接口路径不存在"))
			return
		}
		if r.Method != http.MethodGet && r.Method != http.MethodHead {
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		requestPath := strings.TrimPrefix(r.URL.Path, "/")
		if requestPath == "" {
			requestPath = "index.html"
		}
		data, err := fs.ReadFile(distFS, requestPath)
		if err != nil {
			data, _ = fs.ReadFile(distFS, "index.html")
			requestPath = "index.html"
		}
		contentType := mime.TypeByExtension(filepath.Ext(requestPath))
		if contentType == "" {
			contentType = "application/octet-stream"
		}
		if strings.HasSuffix(requestPath, ".js") {
			contentType = "text/javascript; charset=utf-8"
		} else if strings.HasSuffix(requestPath, ".css") {
			contentType = "text/css; charset=utf-8"
		} else if strings.HasSuffix(requestPath, ".html") {
			contentType = "text/html; charset=utf-8"
		}
		w.Header().Set("Content-Type", contentType)
		_, _ = w.Write(data)
	})
	return mux
}

func main() {
	var rootFlag string
	var portFlag int
	var noBrowser, lowMemory bool
	flag.StringVar(&rootFlag, "root", "", "项目/数据根目录")
	flag.IntVar(&portFlag, "port", 0, "监听端口（默认 8000，占用时自动选择空闲端口）")
	flag.BoolVar(&noBrowser, "no-browser", false, "不自动打开默认浏览器")
	flag.BoolVar(&lowMemory, "low-memory", false, "低内存模式")
	flag.Parse()

	sub, err := fs.Sub(embeddedFiles, "embedded")
	if err != nil {
		panic(err)
	}
	assetsFS = sub
	root, err := resolveRoot(rootFlag)
	if err != nil {
		panic(err)
	}
	dataDir := os.Getenv("ACCOUNTING_DATA_DIR")
	if dataDir == "" {
		dataDir = filepath.Join(root, "data")
	}
	manager, err := newLedgerManager(dataDir, assetsFS)
	if err != nil {
		panic(err)
	}
	port, err := pickPort(portFlag)
	if err != nil {
		fmt.Fprintln(os.Stderr, "衡账启动失败：", err)
		os.Exit(1)
	}
	listener, err := net.Listen("tcp4", fmt.Sprintf("127.0.0.1:%d", port))
	if err != nil {
		fmt.Fprintln(os.Stderr, "衡账启动失败：", err)
		os.Exit(1)
	}
	shutdownCh := make(chan struct{}, 1)
	app := &appServer{manager: manager}
	autoExit := os.Getenv("ACCOUNTING_DISABLE_AUTO_EXIT") != "1"
	app.sessions = newBrowserSessionManager(autoExit, func() {
		select {
		case shutdownCh <- struct{}{}:
		default:
		}
	})
	httpServer := &http.Server{Handler: app.routes(), ReadHeaderTimeout: 15 * time.Second}
	if runtime.GOOS == "windows" {
		_ = syscallLockMemory(manager)
	}
	url := fmt.Sprintf("http://127.0.0.1:%d/", port)
	fmt.Printf("衡账 · 本地纯净 Go 版 v%s\n", serverVersion)
	fmt.Printf("访问地址：%s\n", url)
	fmt.Printf("数据目录：%s\n", dataDir)
	mode := "标准模式"
	if lowMemory {
		mode = "低内存模式"
	}
	fmt.Printf("运行配置：%s\n", mode)
	fmt.Println("所有业务修改实时提交；关闭最后一个浏览器页面后自动落盘并退出。")
	if !noBrowser {
		go func() {
			time.Sleep(350 * time.Millisecond)
			var cmd *exec.Cmd
			if runtime.GOOS == "windows" {
				cmd = exec.Command("rundll32", "url.dll,FileProtocolHandler", url)
			} else {
				cmd = exec.Command("xdg-open", url)
			}
			_ = cmd.Start()
		}()
	}
	signalCh := make(chan os.Signal, 1)
	signal.Notify(signalCh, os.Interrupt, syscall.SIGTERM)
	go func() {
		<-signalCh
		select {
		case shutdownCh <- struct{}{}:
		default:
		}
	}()
	go func() {
		if err := httpServer.Serve(listener); err != nil && !errors.Is(err, http.ErrServerClosed) {
			fmt.Fprintln(os.Stderr, "HTTP 服务错误：", err)
			select {
			case shutdownCh <- struct{}{}:
			default:
			}
		}
	}()
	<-shutdownCh
	app.sessions.close()
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	_ = httpServer.Shutdown(ctx)
	manager.closeAll() // PRAGMA wal_checkpoint(TRUNCATE) + close = all accepted changes on disk.
	fmt.Println("衡账已保存全部已提交修改并退出。")
}

func resolveRoot(explicit string) (string, error) {
	if strings.TrimSpace(explicit) != "" {
		return filepath.Abs(explicit)
	}
	exe, _ := os.Executable()
	return filepath.Dir(exe), nil
}

func pickPort(requested int) (int, error) {
	if requested > 0 {
		if requested > 65535 {
			return 0, errors.New("端口必须在 1-65535 之间")
		}
		ln, err := net.Listen("tcp4", fmt.Sprintf("127.0.0.1:%d", requested))
		if err != nil {
			return 0, fmt.Errorf("指定端口 %d 已被占用", requested)
		}
		_ = ln.Close()
		return requested, nil
	}
	if ln, err := net.Listen("tcp4", "127.0.0.1:8000"); err == nil {
		_ = ln.Close()
		return 8000, nil
	}
	ln, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		return 0, errors.New("没有可用的本机回环端口")
	}
	defer ln.Close()
	return ln.Addr().(*net.TCPAddr).Port, nil
}

func syscallLockMemory(manager *ledgerManager) error {
	// Placeholder hook: modernc/sqlite is pure Go and has no separate native runtime.
	return nil
}
