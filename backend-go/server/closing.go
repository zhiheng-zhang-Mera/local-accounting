package main

import (
	"database/sql"
	"fmt"
	"sort"
	"time"
)

func periodEnd(period string) string {
	y, m := int(toInt(period[:4])), int(toInt(period[5:7]))
	return time.Date(y, time.Month(m+1), 0, 0, 0, 0, 0, time.UTC).Format("2006-01-02")
}

func profitLossMovements(q dbtx, period string) (map[string]int64, error) {
	infos, err := accountInfos(q)
	if err != nil {
		return nil, err
	}
	_, leafMap := accountTree(infos)
	pnlLeaves := map[string]bool{}
	for _, a := range infos {
		if a.Category == "PROFIT_LOSS" {
			for _, l := range leafMap[a.Code] {
				pnlLeaves[l] = true
			}
		}
	}
	mov, err := movementByKey(q, period, period, true, "", "")
	if err != nil {
		return nil, err
	}
	result := map[string]int64{}
	for k, raw := range mov {
		if pnlLeaves[k.code] && raw != 0 {
			result[k.code] += raw
		}
	}
	return result, nil
}

func carryForwardProfit(db *sql.DB, period string, payload map[string]any) (map[string]any, error) {
	if err := requirePeriod(period); err != nil {
		return nil, err
	}
	if err := requireOpenPeriod(db, period); err != nil {
		return nil, err
	}
	existing, err := queryOne(db, "SELECT 1 FROM vouchers WHERE period = ? AND source = 'PROFIT_CARRY_FORWARD' LIMIT 1", period)
	if err != nil {
		return nil, err
	}
	if existing != nil {
		return nil, apiErrStatus(409, "ALREADY_CARRIED_FORWARD", "期间 %s 已存在结转损益凭证", period)
	}
	movements, err := profitLossMovements(db, period)
	if err != nil {
		return nil, err
	}
	if len(movements) == 0 {
		return nil, apiErr("NOTHING_TO_CARRY_FORWARD", "期间 %s 没有可结转的损益发生额", period)
	}
	infos, err := accountInfos(db)
	if err != nil {
		return nil, err
	}
	byCode := map[string]AccountInfo{}
	for _, a := range infos {
		byCode[a.Code] = a
	}
	a3103, ok := byCode["3103"]
	if !ok || !a3103.IsLeaf || !a3103.IsActive {
		return nil, apiErr("ACCOUNT_NOT_LEAF", "本年利润科目 3103 不可用，无法结转损益")
	}
	codes := make([]string, 0, len(movements))
	for c := range movements {
		codes = append(codes, c)
	}
	sort.Strings(codes)
	var lines []any
	var netRaw int64
	for _, code := range codes {
		raw := movements[code]
		if raw > 0 {
			lines = append(lines, map[string]any{"summary": "结转本期损益", "account_code": code, "aux_item_id": nil, "debit_cents": 0, "credit_cents": raw, "cash_flow_code": nil})
		} else {
			lines = append(lines, map[string]any{"summary": "结转本期损益", "account_code": code, "aux_item_id": nil, "debit_cents": -raw, "credit_cents": 0, "cash_flow_code": nil})
		}
		netRaw += raw
	}
	if netRaw > 0 {
		lines = append(lines, map[string]any{"summary": "结转本期损益", "account_code": "3103", "aux_item_id": nil, "debit_cents": netRaw, "credit_cents": 0, "cash_flow_code": nil})
	} else if netRaw < 0 {
		lines = append(lines, map[string]any{"summary": "结转本期损益", "account_code": "3103", "aux_item_id": nil, "debit_cents": 0, "credit_cents": -netRaw, "cash_flow_code": nil})
	}
	actor := toStr(payload["actor"])
	voucherDate := toStr(payload["voucher_date"])
	if voucherDate == "" {
		voucherDate = periodEnd(period)
	}
	word := toStr(payload["voucher_word"])
	if word == "" {
		word = "记"
	}
	voucherPayload := map[string]any{"voucher_date": voucherDate, "voucher_word": word, "prepared_by": actor, "lines": lines}
	return createVoucher(db, voucherPayload, "PROFIT_CARRY_FORWARD", actor)
}

func closePeriod(db *sql.DB, period, actor string) (map[string]any, error) {
	if err := requirePeriod(period); err != nil {
		return nil, err
	}
	if err := ensurePeriod(db, period); err != nil {
		return nil, err
	}
	current, err := queryOne(db, "SELECT * FROM accounting_periods WHERE period = ?", period)
	if err != nil {
		return nil, err
	}
	if current == nil {
		return nil, apiErrStatus(404, "PERIOD_NOT_FOUND", "期间 %s 不存在", period)
	}
	if boolInt(current["is_closed"]) {
		return nil, apiErrStatus(409, "PERIOD_ALREADY_CLOSED", "期间 %s 已经结账", period)
	}
	trial, err := openingTrialSummary(db, int(toInt(period[:4])))
	if err != nil {
		return nil, err
	}
	if !truthy(trial["balanced"]) {
		return nil, apiErr("OPENING_UNBALANCED", "年度期初余额试算不平衡，不能结账")
	}
	unposted, err := queryMaps(db, "SELECT id, voucher_no, status FROM vouchers WHERE period = ? AND status <> 'POSTED' ORDER BY voucher_no", period)
	if err != nil {
		return nil, err
	}
	if len(unposted) > 0 {
		e := apiErrStatus(409, "PERIOD_HAS_UNPOSTED_VOUCHERS", "期间 %s 仍有未过账凭证，不能结账", period)
		e.Details = map[string]any{"vouchers": unposted}
		return nil, e
	}
	earlier, err := queryOne(db, `SELECT ap.period FROM accounting_periods ap
		WHERE ap.period < ? AND ap.is_closed = 0 AND EXISTS (SELECT 1 FROM vouchers v WHERE v.period = ap.period)
		ORDER BY ap.period LIMIT 1`, period)
	if err != nil {
		return nil, err
	}
	if earlier != nil {
		return nil, apiErrStatus(409, "PERIOD_CLOSE_ORDER", "请先结账更早期间 %s，再结账 %s", toStr(earlier["period"]), period)
	}
	movements, err := profitLossMovements(db, period)
	if err != nil {
		return nil, err
	}
	if len(movements) > 0 {
		carried, err := queryOne(db, "SELECT id FROM vouchers WHERE period = ? AND source = 'PROFIT_CARRY_FORWARD' AND status = 'POSTED' LIMIT 1", period)
		if err != nil {
			return nil, err
		}
		if carried == nil {
			return nil, apiErr("CARRY_FORWARD_REQUIRED", "期间 %s 有损益发生额，请先生成并过账结转损益凭证", period)
		}
	}
	now := nowUTC()
	if err := beginTx(db, func(tx *sql.Tx) error {
		if _, err := tx.Exec("UPDATE accounting_periods SET is_closed=1, closed_at=? WHERE period=?", now, period); err != nil {
			return err
		}
		return insertAudit(tx, "PERIOD_CLOSE", "accounting_period", period, period, actor, nil)
	}); err != nil {
		return nil, err
	}
	return map[string]any{"period": period, "is_closed": true, "closed_at": now}, nil
}

func reopenPeriod(db *sql.DB, period, actor string) (map[string]any, error) {
	if err := requirePeriod(period); err != nil {
		return nil, err
	}
	current, err := queryOne(db, "SELECT * FROM accounting_periods WHERE period = ?", period)
	if err != nil {
		return nil, err
	}
	if current == nil {
		return nil, apiErrStatus(404, "PERIOD_NOT_FOUND", "期间 %s 不存在", period)
	}
	if !boolInt(current["is_closed"]) {
		return nil, apiErrStatus(409, "PERIOD_NOT_CLOSED", "期间 %s 尚未结账", period)
	}
	later, err := queryOne(db, "SELECT period FROM accounting_periods WHERE period > ? AND is_closed = 1 ORDER BY period DESC LIMIT 1", period)
	if err != nil {
		return nil, err
	}
	if later != nil {
		return nil, apiErrStatus(409, "PERIOD_REOPEN_ORDER", "必须先反结账更晚期间 %s，再反结账 %s", toStr(later["period"]), period)
	}
	if err := beginTx(db, func(tx *sql.Tx) error {
		if _, err := tx.Exec("UPDATE accounting_periods SET is_closed=0, closed_at=NULL WHERE period=?", period); err != nil {
			return err
		}
		return insertAudit(tx, "PERIOD_REOPEN", "accounting_period", period, period, actor, nil)
	}); err != nil {
		return nil, err
	}
	return map[string]any{"period": period, "is_closed": false, "closed_at": nil}, nil
}

var _ = fmt.Sprintf
