package main

import (
	"net/http"
	"strings"
)

// Each supported field reads from a single, fixed source in the current ledger.
var suggestionSources = map[string]string{
	"customer_code":   "SELECT code AS value FROM aux_items WHERE aux_type = 'customer'",
	"customer_name":   "SELECT name AS value FROM aux_items WHERE aux_type = 'customer'",
	"contact_name":    "SELECT contact_name AS value FROM customer_companies",
	"phone":           "SELECT phone AS value FROM customer_companies",
	"product_name":    "SELECT product_name AS value FROM customer_trades UNION ALL SELECT product_name FROM inventory_opening",
	"trade_note":      "SELECT note AS value FROM customer_trades",
	"cash_flow_note":  "SELECT note AS value FROM customer_cash_flows",
	"prepared_by":     "SELECT prepared_by AS value FROM vouchers",
	"voucher_summary": "SELECT summary AS value FROM voucher_lines",
}

func (a *appServer) suggestFieldValues(w http.ResponseWriter, r *http.Request) error {
	source, ok := suggestionSources[r.PathValue("field")]
	if !ok {
		return apiErrStatus(http.StatusNotFound, "NOT_FOUND", "不支持此字段联想")
	}
	db, _, err := a.db(r)
	if err != nil {
		return err
	}
	values := []string{}
	keyword := strings.TrimSpace(r.URL.Query().Get("q"))
	if keyword != "" {
		rows, err := db.QueryContext(r.Context(), `
			SELECT DISTINCT trim(value) AS suggestion FROM (`+source+`)
			WHERE trim(value) <> '' AND instr(lower(trim(value)), lower(?)) > 0
			  AND lower(trim(value)) <> lower(?)
			ORDER BY instr(lower(trim(value)), lower(?)), suggestion COLLATE NOCASE, suggestion
			LIMIT 8`, keyword, keyword, keyword)
		if err != nil {
			return err
		}
		defer rows.Close()
		for rows.Next() {
			var value string
			if err := rows.Scan(&value); err != nil {
				return err
			}
			values = append(values, value)
		}
		if err := rows.Err(); err != nil {
			return err
		}
	}
	writeJSON(w, http.StatusOK, values)
	return nil
}
