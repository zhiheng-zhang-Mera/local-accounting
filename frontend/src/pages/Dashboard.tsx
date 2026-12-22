import { useEffect, useState } from 'react'
import { api, errorMessage, type AnyRecord } from '../api'
import { formatCents } from '../lib/money'

type Props = {
  ledgerId: string
  period: string
  companyName: string
  onNavigate: (page: string) => void
}

const DEBT_LABEL: Record<string, string> = {
  SETTLED: '已结清',
  CUSTOMER_OWES: '客户欠款',
  WE_OWE: '我方欠款',
  BOTH: '双向欠款',
}

export default function Dashboard({ ledgerId, period, companyName, onNavigate }: Props) {
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [balance, setBalance] = useState<AnyRecord | null>(null)
  const [income, setIncome] = useState<AnyRecord | null>(null)
  const [cashFlow, setCashFlow] = useState<AnyRecord | null>(null)
  const [customers, setCustomers] = useState<AnyRecord[]>([])
  const [periodInfo, setPeriodInfo] = useState<AnyRecord | null>(null)

  useEffect(() => {
    let active = true
    setLoading(true)
    setError('')
    Promise.all([
      api(`/ledgers/${ledgerId}/reports/balance-sheet${`?period=${period}`}`),
      api(`/ledgers/${ledgerId}/reports/income-statement?period=${period}`),
      api(`/ledgers/${ledgerId}/reports/cash-flow-statement?period=${period}`),
      api(`/ledgers/${ledgerId}/customer-companies?page_size=200`),
      api(`/ledgers/${ledgerId}/periods`),
    ])
      .then(([bs, inc, cf, customersRes, periods]) => {
        if (!active) return
        setBalance(bs)
        setIncome(inc)
        setCashFlow(cf)
        setCustomers(customersRes.items ?? [])
        setPeriodInfo((periods as AnyRecord[]).find((item) => item.period === period) ?? null)
      })
      .catch((err) => {
        if (active) setError(errorMessage(err))
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [ledgerId, period])

  const bsRow = (line: string) =>
    balance?.rows?.find((row: AnyRecord) => row.line_no === line)?.primary_cents ?? 0
  const incRow = (line: string) =>
    income?.rows?.find((row: AnyRecord) => row.line_no === line)?.primary_cents ?? 0
  const cfRow = (line: string) =>
    cashFlow?.rows?.find((row: AnyRecord) => row.line_no === line)?.primary_cents ?? 0
  const debtCustomers = [...customers]
    .filter((item) => item.lifetime_totals.has_debt)
    .sort((a, b) => b.lifetime_totals.receivable_cents - a.lifetime_totals.receivable_cents)
    .slice(0, 6)

  if (loading) {
    return <div className="panel loading-panel">正在读取账簿与报表数据……</div>
  }

  return (
    <div className="page-stack">
      {error && <div className="alert alert-error">{error}</div>}
      <div className="welcome-band">
        <div>
          <span className="eyebrow">工作台</span>
          <h2>{companyName || '我的小微企业'}</h2>
          <p>会计期间 {period} · 数据只保存在这台电脑上，凭证驱动账簿与报表。</p>
        </div>
        <div className="welcome-actions">
          <button className="btn btn-primary" onClick={() => onNavigate('vouchers')}>新增凭证</button>
          <button className="btn" onClick={() => onNavigate('customers')}>客户经营台账</button>
          <button className="btn" onClick={() => onNavigate('reports')}>查看财务报表</button>
        </div>
      </div>

      {periodInfo?.is_closed && (
        <div className="alert alert-info">当前期间 {period} 已结账，凭证与账簿已锁定；如需调整，请先在“期末处理”反结账。</div>
      )}

      <div className="stat-grid">
        <div className="stat-card">
          <span>资产总计</span>
          <strong>{formatCents(bsRow('30'))}</strong>
          <small>期末余额</small>
        </div>
        <div className="stat-card">
          <span>负债合计</span>
          <strong>{formatCents(bsRow('47'))}</strong>
          <small>期末余额</small>
        </div>
        <div className="stat-card">
          <span>所有者权益</span>
          <strong>{formatCents(bsRow('52'))}</strong>
          <small>含本年未分配利润</small>
        </div>
        <div className="stat-card">
          <span>营业收入 · 本年累计</span>
          <strong>{formatCents(incRow('1'))}</strong>
          <small>净利润 {formatCents(incRow('32'))}</small>
        </div>
        <div className="stat-card">
          <span>货币资金 · 期末</span>
          <strong>{formatCents(bsRow('1'))}</strong>
          <small>现金流净增加 {formatCents(cfRow('20'))}</small>
        </div>
        <div className="stat-card">
          <span>应收账款 · 期末</span>
          <strong>{formatCents(bsRow('4'))}</strong>
          <small>已按辅助项余额方向重分类</small>
        </div>
      </div>

      <div className="two-column">
        <section className="panel">
          <div className="panel-header">
            <div>
              <h3>客户公司欠款提示</h3>
              <p>持续总额跨月、跨年不清零；红色表示客户尚欠我方款项。</p>
            </div>
            <button className="link-button" onClick={() => onNavigate('customers')}>进入台账 →</button>
          </div>
          {debtCustomers.length === 0 ? (
            <div className="empty-state">当前没有欠款客户，客户往来均已结清。</div>
          ) : (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>客户公司</th>
                    <th className="num">持续总额</th>
                    <th className="num">应收余额</th>
                    <th>状态</th>
                  </tr>
                </thead>
                <tbody>
                  {debtCustomers.map((item) => (
                    <tr key={item.id}>
                      <td>
                        <span className="cell-code">{item.code}</span> {item.name}
                      </td>
                      <td className="num">{formatCents(item.lifetime_totals.continuous_total_cents)}</td>
                      <td className="num danger">{formatCents(item.lifetime_totals.receivable_cents)}</td>
                      <td><span className="tag tag-red">{DEBT_LABEL[item.lifetime_totals.debt_status] ?? '欠款'}</span></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section className="panel">
          <div className="panel-header">
            <div>
              <h3>本期操作入口</h3>
              <p>按财务流程完成本月记账与结账。</p>
            </div>
          </div>
          <div className="quick-grid">
            <button onClick={() => onNavigate('vouchers')}><b>填制凭证</b><span>键盘流分录、借贷平衡校验</span></button>
            <button onClick={() => onNavigate('books')}><b>查询账簿</b><span>科目余额表、序时账、明细账</span></button>
            <button onClick={() => onNavigate('reports')}><b>生成报表</b><span>资产负债表、利润表、现金流量表</span></button>
            <button onClick={() => onNavigate('closing')}><b>期末处理</b><span>结转损益、期末结账、逐期反结账</span></button>
          </div>
          {!periodInfo && (
            <p className="muted-note">当前期间尚无凭证记录；可以新增凭证或先维护期初余额。</p>
          )}
        </section>
      </div>
    </div>
  )
}
