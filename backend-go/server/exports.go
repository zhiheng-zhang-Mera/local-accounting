package main

import (
	"archive/zip"
	"bytes"
	"encoding/csv"
	"encoding/json"
	"fmt"
	"sort"
	"strconv"
	"strings"
)

type csvDatasetDef struct {
	key      string
	filename string
	build    func(dbtx, string) ([][]string, []string, error)
}

func csvBytes(headers []string, records [][]string) []byte {
	var buf bytes.Buffer
	buf.Write([]byte{0xEF, 0xBB, 0xBF})
	w := csv.NewWriter(&buf)
	w.UseCRLF = true
	_ = w.Write(headers)
	for _, r := range records {
		_ = w.Write(r)
	}
	w.Flush()
	return buf.Bytes()
}

func formatYuan(cents int64) string {
	sign := ""
	if cents < 0 {
		sign = "-"
		cents = -cents
	}
	return fmt.Sprintf("%s%d.%02d", sign, cents/100, cents%100)
}

var csvDatasets []csvDatasetDef

func init() {
	csvDatasets = []csvDatasetDef{
		{"accounts", "科目表.csv", func(q dbtx, period string) ([][]string, []string, error) {
			rows, err := queryMaps(q, "SELECT * FROM accounts ORDER BY code")
			if err != nil {
				return nil, nil, err
			}
			labels := map[string]string{"ASSET": "资产", "LIABILITY": "负债", "EQUITY": "所有者权益", "COST": "成本", "PROFIT_LOSS": "损益"}
			var out [][]string
			for _, r := range rows {
				aux := strings.Join(parseAuxTypes(toStr(r["aux_types"])), "/")
				direction := "贷"
				if toInt(r["direction"]) == 1 {
					direction = "借"
				}
				leaf, active := "否", "停用"
				if boolInt(r["is_leaf"]) {
					leaf = "是"
				}
				if boolInt(r["is_active"]) {
					active = "启用"
				}
				out = append(out, []string{toStr(r["code"]), toStr(r["name"]), toStr(r["parent_code"]), labels[toStr(r["category"])], direction, leaf, aux, active})
			}
			return out, []string{"科目编码", "科目名称", "上级科目编码", "类别", "余额方向", "是否末级", "辅助核算", "启用状态"}, nil
		}},
		{"aux_items", "辅助核算档案.csv", func(q dbtx, period string) ([][]string, []string, error) {
			rows, err := queryMaps(q, "SELECT * FROM aux_items ORDER BY aux_type, code, id")
			if err != nil {
				return nil, nil, err
			}
			var out [][]string
			for _, r := range rows {
				out = append(out, []string{fmt.Sprint(r["id"]), toStr(r["aux_type"]), toStr(r["code"]), toStr(r["name"]), fmt.Sprint(toInt(r["is_active"]))})
			}
			return out, []string{"辅助核算ID", "类型", "编码", "名称", "启用"}, nil
		}},
		{"opening_balances", "年度期初余额.csv", func(q dbtx, period string) ([][]string, []string, error) {
			fy := int(toInt(period[:4]))
			view, err := getOpeningView(q, fy)
			if err != nil {
				return nil, nil, err
			}
			var out [][]string
			for _, item := range view["items"].([]map[string]any) {
				amount := toInt(item["opening_cents"])
				out = append(out, []string{fmt.Sprint(fy), toStr(item["account_code"]), fmt.Sprint(item["aux_item_id"]), fmt.Sprint(amount), formatYuan(amount)})
			}
			return out, []string{"会计年度", "科目编码", "辅助核算ID", "期初余额(分)", "期初余额(元)"}, nil
		}},
		{"vouchers", "凭证列表.csv", func(q dbtx, period string) ([][]string, []string, error) {
			rows, err := queryMaps(q, "SELECT * FROM vouchers WHERE period = ? ORDER BY voucher_date, voucher_word, voucher_no, id", period)
			if err != nil {
				return nil, nil, err
			}
			var out [][]string
			for _, r := range rows {
				summary, _ := getVoucherSummary(q, toInt(r["id"]))
				out = append(out, []string{fmt.Sprint(r["id"]), toStr(r["voucher_date"]), toStr(r["voucher_word"]), fmt.Sprint(r["voucher_no"]), toStr(r["status"]), toStr(r["prepared_by"]), toStr(r["audited_by"]), toStr(r["posted_at"]), toStr(summary["summary"]), fmt.Sprint(summary["line_count"]), fmt.Sprint(summary["debit_total_cents"]), formatYuan(toInt(summary["debit_total_cents"])), fmt.Sprint(summary["credit_total_cents"]), formatYuan(toInt(summary["credit_total_cents"]))})
			}
			return out, []string{"凭证ID", "凭证日期", "凭证字", "凭证号", "状态", "制单人", "审核人", "过账时间", "摘要", "分录数", "借方合计(分)", "借方合计(元)", "贷方合计(分)", "贷方合计(元)"}, nil
		}},
		{"voucher_lines", "凭证分录.csv", func(q dbtx, period string) ([][]string, []string, error) {
			rows, err := queryMaps(q, `SELECT v.voucher_date, v.voucher_word, v.voucher_no, v.status, vl.line_no, vl.summary, vl.account_code, a.name AS account_name, vl.aux_item_id, ai.name AS aux_name, vl.debit_cents, vl.credit_cents, vl.cash_flow_code
				FROM voucher_lines vl JOIN vouchers v ON v.id=vl.voucher_id JOIN accounts a ON a.code=vl.account_code LEFT JOIN aux_items ai ON ai.id=vl.aux_item_id
				WHERE v.period = ? ORDER BY v.voucher_date, v.voucher_word, v.voucher_no, vl.line_no, vl.id`, period)
			if err != nil {
				return nil, nil, err
			}
			var out [][]string
			for _, r := range rows {
				out = append(out, []string{toStr(r["voucher_date"]), toStr(r["voucher_word"]), fmt.Sprint(r["voucher_no"]), toStr(r["status"]), fmt.Sprint(r["line_no"]), toStr(r["summary"]), toStr(r["account_code"]), toStr(r["account_name"]), toStr(r["aux_name"]), fmt.Sprint(r["debit_cents"]), formatYuan(toInt(r["debit_cents"])), fmt.Sprint(r["credit_cents"]), formatYuan(toInt(r["credit_cents"])), toStr(r["cash_flow_code"])})
			}
			return out, []string{"凭证日期", "凭证字", "凭证号", "状态", "行号", "摘要", "科目编码", "科目名称", "辅助核算名称", "借方(分)", "借方(元)", "贷方(分)", "贷方(元)", "现金流量项目编码"}, nil
		}},
		{"account_balances", "科目余额表.csv", func(q dbtx, period string) ([][]string, []string, error) {
			rows, err := accountBalances(q, period, true, 1, 100000)
			if err != nil {
				return nil, nil, err
			}
			var out [][]string
			for _, r := range rows["items"].([]map[string]any) {
				out = append(out, []string{toStr(r["account_code"]), toStr(r["account_name"]), toStr(r["category"]), fmt.Sprint(r["opening_debit_cents"]), formatYuan(toInt(r["opening_debit_cents"])), fmt.Sprint(r["opening_credit_cents"]), formatYuan(toInt(r["opening_credit_cents"])), fmt.Sprint(r["period_debit_cents"]), formatYuan(toInt(r["period_debit_cents"])), fmt.Sprint(r["period_credit_cents"]), formatYuan(toInt(r["period_credit_cents"])), fmt.Sprint(r["closing_debit_cents"]), formatYuan(toInt(r["closing_debit_cents"])), fmt.Sprint(r["closing_credit_cents"]), formatYuan(toInt(r["closing_credit_cents"]))})
			}
			return out, []string{"科目编码", "科目名称", "类别", "期初借方(分)", "期初借方(元)", "期初贷方(分)", "期初贷方(元)", "本期借方(分)", "本期借方(元)", "本期贷方(分)", "本期贷方(元)", "期末借方(分)", "期末借方(元)", "期末贷方(分)", "期末贷方(元)"}, nil
		}},
		{"journal", "序时账.csv", func(q dbtx, period string) ([][]string, []string, error) {
			page, err := journal(q, period, 1, 100000)
			if err != nil {
				return nil, nil, err
			}
			var out [][]string
			for _, r := range page["items"].([]map[string]any) {
				out = append(out, []string{toStr(r["voucher_date"]), toStr(r["voucher_word"]), fmt.Sprint(r["voucher_no"]), fmt.Sprint(r["line_no"]), toStr(r["summary"]), toStr(r["account_code"]), toStr(r["account_name"]), toStr(r["aux_item_name"]), fmt.Sprint(r["debit_cents"]), formatYuan(toInt(r["debit_cents"])), fmt.Sprint(r["credit_cents"]), formatYuan(toInt(r["credit_cents"])), toStr(r["cash_flow_code"])})
			}
			return out, []string{"凭证日期", "凭证字", "凭证号", "行号", "摘要", "科目编码", "科目名称", "辅助核算名称", "借方(分)", "借方(元)", "贷方(分)", "贷方(元)", "现金流量项目编码"}, nil
		}},
		{"customers", "客户公司.csv", func(q dbtx, period string) ([][]string, []string, error) {
			page, err := listCustomerCompanies(q, "", false, 1, 100000)
			if err != nil {
				return nil, nil, err
			}
			var out [][]string
			for _, r := range page["items"].([]map[string]any) {
				t := r["lifetime_totals"].(map[string]any)
				out = append(out, []string{fmt.Sprint(r["id"]), toStr(r["code"]), toStr(r["name"]), toStr(r["contact_name"]), toStr(r["phone"]), fmt.Sprint(toInt(t["continuous_total_cents"])), formatYuan(toInt(t["continuous_total_cents"])), fmt.Sprint(toInt(t["total_sales_cents"])), formatYuan(toInt(t["total_sales_cents"])), fmt.Sprint(toInt(t["total_purchases_cents"])), formatYuan(toInt(t["total_purchases_cents"])), fmt.Sprint(toInt(t["total_profit_cents"])), formatYuan(toInt(t["total_profit_cents"])), fmt.Sprint(toInt(t["receivable_cents"])), formatYuan(toInt(t["receivable_cents"])), fmt.Sprint(toInt(t["payable_cents"])), formatYuan(toInt(t["payable_cents"])), toStr(t["debt_status"])})
			}
			return out, []string{"客户ID", "客户编码", "客户公司名称", "联系人", "电话", "持续总额(分)", "持续总额(元)", "累计销售(分)", "累计销售(元)", "累计采购(分)", "累计采购(元)", "累计利润(分)", "累计利润(元)", "应收余额(分)", "应收余额(元)", "应付余额(分)", "应付余额(元)", "欠款状态"}, nil
		}},
		{"customer_trades", "客户交易.csv", func(q dbtx, period string) ([][]string, []string, error) {
			year := int(toInt(period[:4]))
			rows, err := queryMaps(q, `SELECT t.*, a.code AS customer_code, a.name AS customer_name FROM customer_trades t JOIN aux_items a ON a.id=t.customer_id WHERE t.fiscal_year=? ORDER BY t.trade_date, t.id`, year)
			if err != nil {
				return nil, nil, err
			}
			var out [][]string
			for _, r := range rows {
				out = append(out, []string{fmt.Sprint(r["id"]), toStr(r["customer_code"]), toStr(r["customer_name"]), toStr(r["trade_date"]), toStr(r["trade_type"]), toStr(r["product_code"]), toStr(r["product_name"]), toStr(r["unit"]), fmt.Sprint(r["quantity"]), fmt.Sprint(r["unit_price_cents"]), formatYuan(toInt(r["unit_price_cents"])), fmt.Sprint(r["total_amount_cents"]), formatYuan(toInt(r["total_amount_cents"])), fmt.Sprint(r["freight_cents"]), formatYuan(toInt(r["freight_cents"])), fmt.Sprint(r["cost_cents"]), formatYuan(toInt(r["cost_cents"])), fmt.Sprint(r["profit_cents"]), formatYuan(toInt(r["profit_cents"])), toStr(r["note"])})
			}
			return out, []string{"交易ID", "客户编码", "客户公司", "交易日期", "类型", "产品编码", "产品名称", "单位", "数量", "交易单价(分)", "交易单价(元)", "交易总额(分)", "交易总额(元)", "运输费(分)", "运输费(元)", "销售成本(分)", "销售成本(元)", "利润额(分)", "利润额(元)", "备注"}, nil
		}},
		{"customer_cashflows", "客户资金流水.csv", func(q dbtx, period string) ([][]string, []string, error) {
			year := int(toInt(period[:4]))
			rows, err := queryMaps(q, `SELECT f.*, a.code AS customer_code, a.name AS customer_name FROM customer_cash_flows f JOIN aux_items a ON a.id=f.customer_id WHERE f.fiscal_year=? ORDER BY f.flow_date, f.id`, year)
			if err != nil {
				return nil, nil, err
			}
			var out [][]string
			for _, r := range rows {
				out = append(out, []string{fmt.Sprint(r["id"]), toStr(r["customer_code"]), toStr(r["customer_name"]), toStr(r["flow_date"]), toStr(r["direction"]), fmt.Sprint(r["amount_cents"]), formatYuan(toInt(r["amount_cents"])), toStr(r["flow_type"]), toStr(r["note"])})
			}
			return out, []string{"流水ID", "客户编码", "客户公司", "发生日期", "方向", "金额(分)", "金额(元)", "类型", "备注"}, nil
		}},
		{"balance_sheet", "资产负债表.csv", reportCSV("balance_sheet")},
		{"income_statement", "利润表.csv", reportCSV("income_statement")},
		{"cash_flow_statement", "现金流量表.csv", reportCSV("cash_flow_statement")},
	}
}

func parseAuxTypes(raw string) []string {
	var aux []string
	_ = json.Unmarshal([]byte(raw), &aux)
	return aux
}

func reportCSV(reportID string) func(dbtx, string) ([][]string, []string, error) {
	return func(q dbtx, period string) ([][]string, []string, error) {
		report, err := getReport(q, reportID, period)
		if err != nil {
			return nil, nil, err
		}
		var out [][]string
		for _, r := range report["rows"].([]map[string]any) {
			out = append(out, []string{toStr(r["line_no"]), toStr(r["label"]), fmt.Sprint(r["primary_cents"]), formatYuan(toInt(r["primary_cents"])), fmt.Sprint(r["secondary_cents"]), formatYuan(toInt(r["secondary_cents"]))})
		}
		headers := []string{"行次", "项目", toStr(report["primary_heading"]) + "(分)", toStr(report["primary_heading"]) + "(元)", toStr(report["secondary_heading"]) + "(分)", toStr(report["secondary_heading"]) + "(元)"}
		return out, headers, nil
	}
}

func findCSVDataset(key string) *csvDatasetDef {
	for i := range csvDatasets {
		if csvDatasets[i].key == key {
			return &csvDatasets[i]
		}
	}
	return nil
}

func csvDataset(q dbtx, period, dataset string) (string, []byte, error) {
	if err := requirePeriod(period); err != nil {
		return "", nil, err
	}
	def := findCSVDataset(dataset)
	if def == nil {
		return "", nil, apiErrStatus(404, "CSV_DATASET_NOT_FOUND", "CSV 数据集 %s 不存在", dataset)
	}
	rows, headers, err := def.build(q, period)
	if err != nil {
		return "", nil, err
	}
	return def.filename, csvBytes(headers, rows), nil
}

func csvBundleZip(q dbtx, ledgerID, period string) ([]byte, error) {
	if err := requirePeriod(period); err != nil {
		return nil, err
	}
	var buf bytes.Buffer
	zw := zip.NewWriter(&buf)
	folder := "衡账CSV导出_" + period
	for _, def := range csvDatasets {
		rows, headers, err := def.build(q, period)
		if err != nil {
			zw.Close()
			return nil, err
		}
		w, err := zw.Create(folder + "/" + def.filename)
		if err != nil {
			zw.Close()
			return nil, err
		}
		if _, err := w.Write(csvBytes(headers, rows)); err != nil {
			zw.Close()
			return nil, err
		}
	}
	info := fmt.Sprintf("账套ID：%s\r\n导出期间：%s\r\n数据集：%d\r\n金额单位：分（同时提供元文本列）\r\n编码：UTF-8 BOM\r\n", ledgerID, period, len(csvDatasets))
	w, _ := zw.Create(folder + "/导出说明.txt")
	_, _ = w.Write(append([]byte{0xEF, 0xBB, 0xBF}, []byte(info)...))
	if err := zw.Close(); err != nil {
		return nil, err
	}
	return buf.Bytes(), nil
}

var _ = sort.Strings
var _ = strconv.Itoa
