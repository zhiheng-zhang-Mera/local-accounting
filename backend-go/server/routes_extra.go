package main

import (
	"fmt"
	"net/http"
	"path/filepath"
	"strconv"
	"strings"
)

func (a *appServer) registerCustomerRoutes(mux *http.ServeMux) {
	mux.HandleFunc("GET /api/v1/ledgers/{id}/customer-companies", a.h(func(w http.ResponseWriter, r *http.Request) error {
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
		result, err := listCustomerCompanies(db, r.URL.Query().Get("keyword"), queryBool(r, "active_only", true), page, size)
		if err != nil {
			return err
		}
		writeJSON(w, 200, result)
		return nil
	}))
	mux.HandleFunc("POST /api/v1/ledgers/{id}/customer-companies", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		payload, err := readJSONMap(r)
		if err != nil {
			return err
		}
		item, err := createCustomerCompany(db, payload)
		if err != nil {
			return err
		}
		writeJSON(w, 201, item)
		return nil
	}))
	mux.HandleFunc("GET /api/v1/ledgers/{id}/customer-companies/{customerId}", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		id, err := pathInt(r, "customerId")
		if err != nil {
			return err
		}
		item, err := getCustomerCompany(db, id)
		if err != nil {
			return err
		}
		writeJSON(w, 200, item)
		return nil
	}))
	mux.HandleFunc("PATCH /api/v1/ledgers/{id}/customer-companies/{customerId}", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		id, err := pathInt(r, "customerId")
		if err != nil {
			return err
		}
		payload, err := readJSONMap(r)
		if err != nil {
			return err
		}
		item, err := updateCustomerCompany(db, id, payload)
		if err != nil {
			return err
		}
		writeJSON(w, 200, item)
		return nil
	}))
	mux.HandleFunc("GET /api/v1/ledgers/{id}/customer-companies/{customerId}/summary", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		id, err := pathInt(r, "customerId")
		if err != nil {
			return err
		}
		result, err := getCustomerSummary(db, id, queryInt(r, "fiscal_year", 0), r.URL.Query().Get("period"))
		if err != nil {
			return err
		}
		writeJSON(w, 200, result)
		return nil
	}))
	mux.HandleFunc("GET /api/v1/ledgers/{id}/customer-companies/{customerId}/trades", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		id, err := pathInt(r, "customerId")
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
		query := r.URL.Query()
		filters := tradeFilters{
			fiscalYear: queryIntPtr(r, "fiscal_year"),
			period:     queryStrPtr(r, "period"),
			keyword:    query.Get("q"),
			tradeType:  query.Get("trade_type"),
			from:       query.Get("date_from"),
			to:         query.Get("date_to"),
		}
		result, err := listCustomerTrades(db, id, filters, page, size)
		if err != nil {
			return err
		}
		writeJSON(w, 200, result)
		return nil
	}))
	mux.HandleFunc("POST /api/v1/ledgers/{id}/customer-companies/{customerId}/trades", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		id, err := pathInt(r, "customerId")
		if err != nil {
			return err
		}
		payload, err := readJSONMap(r)
		if err != nil {
			return err
		}
		item, err := createCustomerTrade(db, id, payload)
		if err != nil {
			return err
		}
		writeJSON(w, 201, item)
		return nil
	}))
	mux.HandleFunc("PATCH /api/v1/ledgers/{id}/customer-companies/{customerId}/trades/{tradeId}", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		cid, err := pathInt(r, "customerId")
		if err != nil {
			return err
		}
		tid, err := pathInt(r, "tradeId")
		if err != nil {
			return err
		}
		payload, err := readJSONMap(r)
		if err != nil {
			return err
		}
		item, err := updateCustomerTrade(db, cid, tid, payload)
		if err != nil {
			return err
		}
		writeJSON(w, 200, item)
		return nil
	}))
	mux.HandleFunc("DELETE /api/v1/ledgers/{id}/customer-companies/{customerId}/trades/{tradeId}", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		cid, err := pathInt(r, "customerId")
		if err != nil {
			return err
		}
		tid, err := pathInt(r, "tradeId")
		if err != nil {
			return err
		}
		if err := deleteCustomerTrade(db, cid, tid); err != nil {
			return err
		}
		w.WriteHeader(204)
		return nil
	}))
	mux.HandleFunc("GET /api/v1/ledgers/{id}/customer-companies/{customerId}/cash-flows", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		id, err := pathInt(r, "customerId")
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
		result, err := listCustomerCashFlows(db, id, queryIntPtr(r, "fiscal_year"), queryStrPtr(r, "period"), page, size)
		if err != nil {
			return err
		}
		writeJSON(w, 200, result)
		return nil
	}))
	mux.HandleFunc("POST /api/v1/ledgers/{id}/customer-companies/{customerId}/cash-flows", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		id, err := pathInt(r, "customerId")
		if err != nil {
			return err
		}
		payload, err := readJSONMap(r)
		if err != nil {
			return err
		}
		item, err := createCustomerCashFlow(db, id, payload)
		if err != nil {
			return err
		}
		writeJSON(w, 201, item)
		return nil
	}))
	mux.HandleFunc("PATCH /api/v1/ledgers/{id}/customer-companies/{customerId}/cash-flows/{flowId}", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		cid, err := pathInt(r, "customerId")
		if err != nil {
			return err
		}
		fid, err := pathInt(r, "flowId")
		if err != nil {
			return err
		}
		payload, err := readJSONMap(r)
		if err != nil {
			return err
		}
		item, err := updateCustomerCashFlow(db, cid, fid, payload)
		if err != nil {
			return err
		}
		writeJSON(w, 200, item)
		return nil
	}))
	mux.HandleFunc("DELETE /api/v1/ledgers/{id}/customer-companies/{customerId}/cash-flows/{flowId}", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		cid, err := pathInt(r, "customerId")
		if err != nil {
			return err
		}
		fid, err := pathInt(r, "flowId")
		if err != nil {
			return err
		}
		if err := deleteCustomerCashFlow(db, cid, fid); err != nil {
			return err
		}
		w.WriteHeader(204)
		return nil
	}))
}

func (a *appServer) registerBankRoutes(mux *http.ServeMux) {
	mux.HandleFunc("POST /api/v1/ledgers/{id}/bank-statements/import", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		if err := r.ParseMultipartForm(64 << 20); err != nil {
			return apiErr("BANK_IMPORT_INVALID", "上传表单无效")
		}
		accountCode := r.FormValue("account_code")
		file, header, err := r.FormFile("file")
		if err != nil {
			return apiErr("BANK_IMPORT_INVALID", "缺少银行流水文件")
		}
		defer file.Close()
		data, err := ioReadAllLimit(file, 20*1024*1024)
		if err != nil {
			return err
		}
		result, err := importBankStatements(db, header.Filename, data, accountCode)
		if err != nil {
			return err
		}
		writeJSON(w, 201, result)
		return nil
	}))
	mux.HandleFunc("GET /api/v1/ledgers/{id}/bank-statements", a.h(func(w http.ResponseWriter, r *http.Request) error {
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
		linked := r.URL.Query().Get("linked")
		if linked == "" {
			linked = "all"
		}
		result, err := listBankStatements(db, r.URL.Query().Get("account_code"), queryInt64Ptr(r, "import_batch_id"), linked, page, size)
		if err != nil {
			return err
		}
		writeJSON(w, 200, result)
		return nil
	}))
	mux.HandleFunc("POST /api/v1/ledgers/{id}/bank-statements/generate-vouchers", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		payload, err := readJSONMap(r)
		if err != nil {
			return err
		}
		result, err := generateBankVouchers(db, payload)
		if err != nil {
			return err
		}
		writeJSON(w, 201, result)
		return nil
	}))
}

func ioReadAllLimit(r interface{ Read([]byte) (int, error) }, limit int64) ([]byte, error) {
	var buf []byte
	chunk := make([]byte, 32*1024)
	for {
		n, err := r.Read(chunk)
		if n > 0 {
			buf = append(buf, chunk[:n]...)
			if int64(len(buf)) > limit {
				return nil, apiErrStatus(413, "FILE_TOO_LARGE", "上传文件过大")
			}
		}
		if err != nil {
			if err.Error() == "EOF" {
				return buf, nil
			}
			return buf, nil
		}
	}
}

func (a *appServer) registerExportAndOpsRoutes(mux *http.ServeMux) {
	mux.HandleFunc("GET /api/v1/ledgers/{id}/exports/csv", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, ledgerID, err := a.db(r)
		if err != nil {
			return err
		}
		period := r.URL.Query().Get("period")
		data, err := csvBundleZip(db, ledgerID, period)
		if err != nil {
			return err
		}
		writeBinary(w, "application/zip", "衡账CSV批量导出-"+period+".zip", data)
		return nil
	}))
	mux.HandleFunc("GET /api/v1/ledgers/{id}/exports/csv/{dataset}", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		filename, data, err := csvDataset(db, r.URL.Query().Get("period"), r.PathValue("dataset"))
		if err != nil {
			return err
		}
		writeBinary(w, "text/csv; charset=utf-8", filename, data)
		return nil
	}))
	mux.HandleFunc("GET /api/v1/ledgers/{id}/audit-logs", a.h(func(w http.ResponseWriter, r *http.Request) error {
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
		result, err := listAuditLogs(db, r.URL.Query().Get("action"), r.URL.Query().Get("entity_type"), r.URL.Query().Get("entity_id"), page, size)
		if err != nil {
			return err
		}
		writeJSON(w, 200, result)
		return nil
	}))
	mux.HandleFunc("POST /api/v1/ledgers/{id}/verify", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, ledgerID, err := a.db(r)
		if err != nil {
			return err
		}
		result, err := verifyLedger(db, ledgerID)
		if err != nil {
			return err
		}
		writeJSON(w, 200, result)
		return nil
	}))
	mux.HandleFunc("GET /api/v1/ledgers/{id}/backup", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, ledgerID, err := a.db(r)
		if err != nil {
			return err
		}
		data, err := exportBackupZip(a.manager, db, ledgerID)
		if err != nil {
			return err
		}
		writeBinary(w, "application/zip", "backup-"+ledgerID+".zip", data)
		return nil
	}))
}

var _ = fmt.Sprintf
var _ = filepath.Base
var _ = strconv.Itoa
var _ = strings.TrimSpace
