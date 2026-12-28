package main

import (
	"database/sql"
	"encoding/json"
	"net/http"
	"strings"
)

const inventoryOpeningSchema = `CREATE TABLE IF NOT EXISTS inventory_opening (
	product_name TEXT NOT NULL CHECK (length(trim(product_name)) > 0),
	unit TEXT NOT NULL DEFAULT '',
	quantity INTEGER NOT NULL CHECK (quantity >= 0),
	PRIMARY KEY (product_name, unit)
) STRICT`

func listInventory(q dbtx) ([]map[string]any, error) {
	return queryMaps(q, `
		WITH movements AS (
			SELECT trim(product_name) AS product_name, trim(unit) AS unit,
				0 AS opening,
				CASE WHEN trade_type = 'BUY' THEN quantity ELSE 0 END AS bought,
				CASE WHEN trade_type = 'SELL' THEN quantity ELSE 0 END AS sold
			FROM customer_trades
			UNION ALL
			SELECT product_name, unit, quantity, 0, 0 FROM inventory_opening
		)
		SELECT product_name, unit, SUM(opening) AS opening_quantity,
			SUM(bought) AS bought_quantity, SUM(sold) AS sold_quantity,
			SUM(opening) + SUM(bought) - SUM(sold) AS stock_quantity
		FROM movements
		GROUP BY product_name, unit
		ORDER BY product_name COLLATE NOCASE, product_name, unit`)
}

func debtOverview(q dbtx) (map[string]any, error) {
	return queryOne(q, `
		SELECT COALESCE(SUM(MAX(receivable_cents, 0)), 0) AS receivable_cents,
			COALESCE(SUM(MAX(payable_cents, 0)), 0) AS payable_cents,
			COALESCE(SUM(MAX(-receivable_cents, 0)), 0) AS received_excess_cents,
			COALESCE(SUM(MAX(-payable_cents, 0)), 0) AS paid_excess_cents
		FROM customer_company_totals`)
}

func (a *appServer) registerInventoryRoutes(mux *http.ServeMux) {
	mux.HandleFunc("GET /api/v1/ledgers/{id}/inventory", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		items, err := listInventory(db)
		if err != nil {
			return err
		}
		writeJSON(w, 200, map[string]any{"items": items})
		return nil
	}))
	mux.HandleFunc("PUT /api/v1/ledgers/{id}/inventory/opening", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		payload, err := readJSONMap(r)
		if err != nil {
			return err
		}
		name := strings.TrimSpace(toStr(payload["product_name"]))
		unit := strings.TrimSpace(toStr(payload["unit"]))
		number, ok := payload["quantity"].(json.Number)
		quantity, err := number.Int64()
		if name == "" || !ok || err != nil || quantity < 0 {
			return apiErr("VALIDATION_ERROR", "请填写产品名称及非负整数期初数量")
		}
		err = beginTx(db, func(tx *sql.Tx) error {
			if _, err := tx.Exec(`INSERT INTO inventory_opening (product_name, unit, quantity)
				VALUES (?, ?, ?) ON CONFLICT (product_name, unit) DO UPDATE SET quantity = excluded.quantity`,
				name, unit, quantity); err != nil {
				return err
			}
			return insertAudit(tx, "INVENTORY_OPENING_SET", "inventory_opening", name, nil, "system",
				map[string]any{"product_name": name, "unit": unit, "quantity": quantity})
		})
		if err != nil {
			return err
		}
		w.WriteHeader(http.StatusNoContent)
		return nil
	}))
	mux.HandleFunc("GET /api/v1/ledgers/{id}/customer-debt-overview", a.h(func(w http.ResponseWriter, r *http.Request) error {
		db, _, err := a.db(r)
		if err != nil {
			return err
		}
		totals, err := debtOverview(db)
		if err != nil {
			return err
		}
		writeJSON(w, 200, totals)
		return nil
	}))
}
