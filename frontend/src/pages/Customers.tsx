import { useEffect, useMemo, useState } from 'react'
import { api, errorMessage, queryString, type AnyRecord } from '../api'
import InventoryPanel, { type StockRow } from '../components/InventoryPanel'
import SuggestionInput from '../components/SuggestionInput'
import { centsToYuanInput, formatCents, yuanInputToCents } from '../lib/money'

type Props = { ledgerId: string; period: string }

const DEBT_LABEL: Record<string, string> = {
  SETTLED: '已结清',
  CUSTOMER_OWES: '客户欠款',
  WE_OWE: '我方欠款',
  BOTH: '双向欠款',
}
const DEBT_CLASS: Record<string, string> = {
  SETTLED: 'tag-green',
  CUSTOMER_OWES: 'tag-red',
  WE_OWE: 'tag-orange',
  BOTH: 'tag-red',
}
const FLOW_LABEL: Record<string, string> = {
  PAYMENT: '货款', REFUND: '退款', ADJUSTMENT: '调整', OTHER: '其他',
}

type TradeForm = {
  trade_date: string
  trade_type: 'SELL' | 'BUY'
  product_name: string
  unit: string
  quantity: string
  unit_price: string
  freight: string
  cost: string
  note: string
}
type FlowForm = { flow_date: string; direction: 'IN' | 'OUT'; amount: string; flow_type: string; note: string }

function defaultTrade(period: string): TradeForm {
  return { trade_date: `${period}-01`, trade_type: 'SELL', product_name: '', unit: '', quantity: '1', unit_price: '', freight: '0', cost: '0', note: '' }
}

const emptyFilters = { q: '', trade_type: '', date_from: '', date_to: '' }
const tradePageSize = 30

export default function Customers({ ledgerId, period }: Props) {
  const [customers, setCustomers] = useState<AnyRecord[]>([])
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [summary, setSummary] = useState<AnyRecord | null>(null)
  const [trades, setTrades] = useState<AnyRecord[]>([])
  const [tradeCount, setTradeCount] = useState(0)
  const [tradePage, setTradePage] = useState(1)
  const [tradeLoading, setTradeLoading] = useState(false)
  const [filterForm, setFilterForm] = useState(emptyFilters)
  const [tradeFilters, setTradeFilters] = useState(emptyFilters)
  const [stock, setStock] = useState<StockRow[]>([])
  const [debt, setDebt] = useState<{ receivable_cents: number; payable_cents: number; received_excess_cents: number; paid_excess_cents: number }>()
  const [revision, setRevision] = useState(0)
  const [flows, setFlows] = useState<AnyRecord[]>([])
  const [tab, setTab] = useState<'trades' | 'flows'>('trades')
  const [showTradeForm, setShowTradeForm] = useState(false)
  const [editingTrade, setEditingTrade] = useState<number | null>(null)
  const [savingTrade, setSavingTrade] = useState(false)
  const [tradeError, setTradeError] = useState('')
  const [showFlowForm, setShowFlowForm] = useState(false)
  const [showCustomerForm, setShowCustomerForm] = useState(false)
  const [customerForm, setCustomerForm] = useState({ code: '', name: '', contact_name: '', phone: '' })
  const [tradeForm, setTradeForm] = useState<TradeForm>(defaultTrade(period))
  const [flowForm, setFlowForm] = useState<FlowForm>({ flow_date: `${period}-01`, direction: 'IN', amount: '', flow_type: 'PAYMENT', note: '' })
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')

  const fiscalYear = period.slice(0, 4)
  const base = `/ledgers/${ledgerId}`
  const customerPath = `${base}/customer-companies/${selectedId}`
  const refresh = () => setRevision((current) => current + 1)

  useEffect(() => {
    const request = new AbortController()
    const init = { signal: request.signal }
    setLoading(true)
    async function loadCustomers() {
      const list: AnyRecord[] = []
      for (let page = 1; ; page += 1) {
        const result = await api<AnyRecord>(`${base}/customer-companies?page_size=500&page=${page}`, init)
        const batch: AnyRecord[] = result.items ?? []
        list.push(...batch)
        if (batch.length < 500 || list.length >= result.total) break
      }
      if (!request.signal.aborted) {
        setCustomers(list)
        setSelectedId((current) => list.some((item) => item.id === current) ? current : list[0]?.id ?? null)
      }
    }
    function report(err: unknown) {
      if (!request.signal.aborted) setError(errorMessage(err))
    }
    loadCustomers().catch(report).finally(() => {
      if (!request.signal.aborted) setLoading(false)
    })
    api<{ items: StockRow[] }>(`${base}/inventory`, init)
      .then((data) => { if (!request.signal.aborted) setStock(data.items) }).catch(report)
    api<NonNullable<typeof debt>>(`${base}/customer-debt-overview`, init)
      .then((data) => { if (!request.signal.aborted) setDebt(data) }).catch(report)
    return () => request.abort()
  }, [base, revision])

  useEffect(() => {
    if (!selectedId) return
    const request = new AbortController()
    const init = { signal: request.signal }
    setFlows([])
    Promise.all([
      api<AnyRecord>(`${customerPath}/summary?fiscal_year=${fiscalYear}&period=${period}`, init),
      api<AnyRecord>(`${customerPath}/cash-flows?fiscal_year=${fiscalYear}&page_size=500`, init),
    ]).then(([summaryData, flowPage]) => {
      if (request.signal.aborted) return
      setSummary(summaryData)
      setFlows(flowPage.items ?? [])
    }).catch((err) => { if (!request.signal.aborted) setError(errorMessage(err)) })
    return () => request.abort()
  }, [customerPath, selectedId, period, fiscalYear, revision])

  useEffect(() => {
    if (!selectedId) return
    const request = new AbortController()
    const params = queryString({ ...tradeFilters, page: tradePage, page_size: tradePageSize })
    setTradeLoading(true)
    setTrades([])
    api<AnyRecord>(`${customerPath}/trades${params}`, { signal: request.signal })
      .then((result) => {
        if (request.signal.aborted) return
        setTradeCount(result.total)
        const lastPage = Math.max(1, Math.ceil(result.total / tradePageSize))
        if (tradePage > lastPage) setTradePage(lastPage)
        else setTrades(result.items ?? [])
      })
      .catch((err) => { if (!request.signal.aborted) setError(errorMessage(err)) })
      .finally(() => { if (!request.signal.aborted) setTradeLoading(false) })
    return () => request.abort()
  }, [customerPath, selectedId, tradeFilters, tradePage, revision])

  const selected = customers.find((item) => item.id === selectedId)
  const currentSummary = summary?.company?.id === selectedId && summary?.as_of_period === period ? summary : null
  const totals = currentSummary?.lifetime_totals
  const annual = currentSummary?.annual_totals
  const monthly = currentSummary?.monthly_totals
  const totalTradePages = Math.max(1, Math.ceil(tradeCount / tradePageSize))
  const productUnits = stock.filter((row) => row.product_name === tradeForm.product_name.trim()).map((row) => row.unit)

  const sortedCustomers = useMemo(
    () => [...customers].sort((a, b) => b.lifetime_totals.continuous_total_cents - a.lifetime_totals.continuous_total_cents),
    [customers],
  )

  const submitCustomer = async () => {
    setError('')
    setMessage('')
    try {
      if (!customerForm.code.trim() || !customerForm.name.trim()) throw new Error('请填写客户公司编码和名称')
      const created = await api<AnyRecord>(`/ledgers/${ledgerId}/customer-companies`, {
        method: 'POST',
        body: JSON.stringify(customerForm),
      })
      setShowCustomerForm(false)
      setCustomerForm({ code: '', name: '', contact_name: '', phone: '' })
      setTradePage(1)
      setSelectedId(created.id)
      refresh()
      setMessage(`客户公司“${created.name}”已建立，持续总额从 0 开始累计。`)
    } catch (err) {
      setError(errorMessage(err))
    }
  }

  const openTrade = (trade?: AnyRecord) => {
    setEditingTrade(trade?.id ?? null)
    setTradeError('')
    setTradeForm(trade ? {
      trade_date: trade.trade_date,
      trade_type: trade.trade_type,
      product_name: trade.product_name,
      unit: trade.unit,
      quantity: String(trade.quantity),
      unit_price: centsToYuanInput(trade.unit_price_cents),
      freight: centsToYuanInput(trade.freight_cents),
      cost: centsToYuanInput(trade.cost_cents),
      note: trade.note,
    } : defaultTrade(period))
    setShowTradeForm(true)
  }

  const submitTrade = async () => {
    if (!selectedId || savingTrade) return
    setTradeError('')
    setMessage('')
    setSavingTrade(true)
    try {
      if (!tradeForm.product_name.trim()) throw new Error('请输入产品名称')
      const quantity = Number(tradeForm.quantity)
      if (!Number.isSafeInteger(quantity) || quantity <= 0) throw new Error('交易数量必须为正整数')
      const path = `${customerPath}/trades${editingTrade === null ? '' : `/${editingTrade}`}`
      await api(path, {
        method: editingTrade === null ? 'POST' : 'PATCH',
        body: JSON.stringify({
          trade_date: tradeForm.trade_date,
          trade_type: tradeForm.trade_type,
          product_name: tradeForm.product_name,
          unit: tradeForm.unit,
          quantity,
          unit_price_cents: yuanInputToCents(tradeForm.unit_price),
          freight_cents: yuanInputToCents(tradeForm.freight),
          cost_cents: tradeForm.trade_type === 'BUY' ? 0 : yuanInputToCents(tradeForm.cost),
          note: tradeForm.note,
        }),
      })
      setShowTradeForm(false)
      refresh()
      setMessage(editingTrade === null ? '交易已记录，库存和欠款余额已更新。' : '交易已更新，库存和欠款余额已重新计算。')
    } catch (err) {
      setTradeError(errorMessage(err))
    } finally {
      setSavingTrade(false)
    }
  }

  const submitFlow = async () => {
    if (!selectedId) return
    setError('')
    setMessage('')
    try {
      await api(`/ledgers/${ledgerId}/customer-companies/${selectedId}/cash-flows`, {
        method: 'POST',
        body: JSON.stringify({
          flow_date: flowForm.flow_date,
          direction: flowForm.direction,
          amount_cents: yuanInputToCents(flowForm.amount),
          flow_type: flowForm.flow_type,
          note: flowForm.note,
        }),
      })
      setShowFlowForm(false)
      refresh()
      setMessage('资金流水已登记，应收/应付余额与持续总额已同步更新。')
    } catch (err) {
      setError(errorMessage(err))
    }
  }

  const deleteTrade = async (tradeId: number) => {
    if (!selectedId || !window.confirm('确定删除这笔交易并回冲库存和欠款余额吗？')) return
    try {
      await api(`/ledgers/${ledgerId}/customer-companies/${selectedId}/trades/${tradeId}`, { method: 'DELETE' })
      refresh()
    } catch (err) {
      setError(errorMessage(err))
    }
  }

  const deleteFlow = async (flowId: number) => {
    if (!selectedId || !window.confirm('确定删除这条资金流水吗？')) return
    try {
      await api(`/ledgers/${ledgerId}/customer-companies/${selectedId}/cash-flows/${flowId}`, { method: 'DELETE' })
      refresh()
    } catch (err) {
      setError(errorMessage(err))
    }
  }

  return (
    <div className="page-stack">
      {error && <div className="alert alert-error">{error}</div>}
      {message && <div className="alert alert-success">{message}</div>}
      <section className="panel">
        <div className="panel-header compact"><div><h3>全账套应收应付</h3><p>累计余额按客户分别汇总，超收和超付单列。</p></div></div>
        <div className="stat-grid compact-stats">
          <div className="stat-card"><span>应收合计</span><strong>{debt ? formatCents(debt.receivable_cents) : '—'}</strong></div>
          <div className="stat-card"><span>应付合计</span><strong>{debt ? formatCents(debt.payable_cents) : '—'}</strong></div>
          <div className="stat-card"><span>超收合计</span><strong>{debt ? formatCents(debt.received_excess_cents) : '—'}</strong></div>
          <div className="stat-card"><span>超付合计</span><strong>{debt ? formatCents(debt.paid_excess_cents) : '—'}</strong></div>
        </div>
      </section>
      <InventoryPanel ledgerId={ledgerId} rows={stock} onSaved={refresh} />
      <div className="customer-layout">
        <aside className="panel customer-list-panel">
          <div className="panel-header compact">
            <div><h3>客户公司</h3><p>共 {customers.length} 家</p></div>
            <button className="btn btn-primary small" onClick={() => setShowCustomerForm(true)}>＋ 新增</button>
          </div>
          {loading ? <div className="empty-state">加载中……</div> : (
            <div className="customer-list">
              {sortedCustomers.map((item) => (
                <button key={item.id} className={`customer-list-item ${item.id === selectedId ? 'active' : ''}`} onClick={() => {
                  if (item.id === selectedId) return
                  setTrades([])
                  setTradeCount(0)
                  setTradePage(1)
                  setSelectedId(item.id)
                }}>
                  <div className="customer-list-top">
                    <strong>{item.name}</strong>
                    <span className={`tag ${DEBT_CLASS[item.lifetime_totals.debt_status]}`}>{DEBT_LABEL[item.lifetime_totals.debt_status]}</span>
                  </div>
                  <div className="customer-list-meta">
                    <span>{item.code}</span>
                    <span>持续总额 {formatCents(item.lifetime_totals.continuous_total_cents)}</span>
                  </div>
                  <div className="customer-list-meta"><span>应收 {formatCents(item.lifetime_totals.receivable_cents)}</span><span>应付 {formatCents(item.lifetime_totals.payable_cents)}</span></div>
                </button>
              ))}
              {customers.length === 0 && <div className="empty-state">还没有客户公司，点击“新增”建立第一份经营台账。</div>}
            </div>
          )}
        </aside>

        <div className="customer-detail">
          {!selectedId ? (
            <section className="panel"><div className="empty-state">请选择或新增客户公司查看经营台账。</div></section>
          ) : (
            <>
              <section className="panel">
                <div className="panel-header">
                  <div>
                    <span className="eyebrow">客户公司经营台账 · {period}</span>
                    <h2>{selected?.name}</h2>
                    <p>编码 {selected?.code} {selected?.contact_name ? `· 联系人 ${selected.contact_name}` : ''} {selected?.phone ? `· ${selected.phone}` : ''}</p>
                  </div>
                  <div className="header-actions">
                    <a className="btn" href={`/api/v1/ledgers/${ledgerId}/exports/csv/customers?period=${period}`}>导出客户 CSV</a>
                    <button className="btn" onClick={() => openTrade()}>＋ 买入/卖出</button>
                    <button className="btn" onClick={() => {
                      setFlowForm({ flow_date: `${period}-01`, direction: 'IN', amount: '', flow_type: 'PAYMENT', note: '' })
                      setShowFlowForm(true)
                    }}>＋ 资金流水</button>
                  </div>
                </div>
                <div className="stat-grid compact-stats">
                  <div className="stat-card blue"><span>持续总额（永不清零）</span><strong>{formatCents(totals?.continuous_total_cents ?? 0)}</strong><small>累计买卖交易总额</small></div>
                  <div className="stat-card"><span>本年累计销售</span><strong>{formatCents(annual?.total_sales_cents ?? 0)}</strong><small>采购 {formatCents(annual?.total_purchases_cents ?? 0)}</small></div>
                  <div className="stat-card"><span>本月销售</span><strong>{formatCents(monthly?.total_sales_cents ?? 0)}</strong><small>本月利润 {formatCents(monthly?.total_profit_cents ?? 0)}</small></div>
                  <div className="stat-card"><span>累计利润额</span><strong>{formatCents(totals?.total_profit_cents ?? 0)}</strong><small>已扣销售成本与运输费</small></div>
                  <div className="stat-card"><span>应收余额（客户欠款）</span><strong className={(totals?.receivable_cents ?? 0) > 0 ? 'danger' : ''}>{formatCents(totals?.receivable_cents ?? 0)}</strong><small>销售总额 − 累计收款</small></div>
                  <div className="stat-card"><span>是否欠款</span><strong>{totals?.has_debt ? DEBT_LABEL[totals.debt_status] : '已结清'}</strong><small>应付余额 {formatCents(totals?.payable_cents ?? 0)}</small></div>
                </div>
                <div className="mini-ledger">
                  <span>累计采购 {formatCents(totals?.total_purchases_cents ?? 0)}</span>
                  <span>运输费合计 {formatCents(totals?.total_freight_cents ?? 0)}</span>
                  <span>累计收款 {formatCents(totals?.total_cash_in_cents ?? 0)}</span>
                  <span>累计付款 {formatCents(totals?.total_cash_out_cents ?? 0)}</span>
                </div>
              </section>
              <section className="panel">
                <div className="tabs">
                  <button className={tab === 'trades' ? 'active' : ''} onClick={() => setTab('trades')}>交易明细</button>
                  <button className={tab === 'flows' ? 'active' : ''} onClick={() => setTab('flows')}>资金流动日志（{flows.length}）</button>
                </div>
                {tab === 'trades' && (
                  <>
                  <form className="toolbar-row" onSubmit={(event) => {
                    event.preventDefault()
                    setError('')
                    setTradePage(1)
                    setTradeFilters({ ...filterForm })
                  }}>
                    <label className="inline-field"><span>关键词</span><input value={filterForm.q} onChange={(event) => setFilterForm({ ...filterForm, q: event.target.value })} placeholder="产品名称、编码或备注" /></label>
                    <label className="inline-field"><span>交易类型</span><select value={filterForm.trade_type} onChange={(event) => setFilterForm({ ...filterForm, trade_type: event.target.value })}><option value="">全部</option><option value="BUY">买入</option><option value="SELL">卖出</option></select></label>
                    <label className="inline-field"><span>起始日期</span><input type="date" value={filterForm.date_from} onChange={(event) => setFilterForm({ ...filterForm, date_from: event.target.value })} /></label>
                    <label className="inline-field"><span>截止日期</span><input type="date" min={filterForm.date_from || undefined} value={filterForm.date_to} onChange={(event) => setFilterForm({ ...filterForm, date_to: event.target.value })} /></label>
                    <button className="btn btn-primary" type="submit">查询</button>
                    <button className="btn" type="button" onClick={() => {
                      setError('')
                      setFilterForm(emptyFilters)
                      setTradeFilters(emptyFilters)
                      setTradePage(1)
                    }}>重置</button>
                  </form>
                  <div className="table-wrap">
                    <table className="data-table">
                      <thead>
                        <tr><th>日期</th><th>类型</th><th>产品</th><th className="num">数量</th><th className="num">单价</th><th className="num">交易总额</th><th className="num">运输费</th><th className="num">销售成本</th><th className="num">利润额</th><th>备注</th><th /></tr>
                      </thead>
                      <tbody>
                        {trades.map((trade) => (
                          <tr key={trade.id}>
                            <td>{trade.trade_date}</td>
                            <td><span className={`tag ${trade.trade_type === 'SELL' ? 'tag-blue' : 'tag-grey'}`}>{trade.trade_type === 'SELL' ? '卖出' : '买入'}</span></td>
                            <td>{trade.product_name}{trade.unit && `（${trade.unit}）`}</td>
                            <td className="num">{trade.quantity}</td>
                            <td className="num">{formatCents(trade.unit_price_cents)}</td>
                            <td className="num">{formatCents(trade.total_amount_cents)}</td>
                            <td className="num">{formatCents(trade.freight_cents)}</td>
                            <td className="num">{formatCents(trade.cost_cents)}</td>
                            <td className={`num ${trade.profit_cents < 0 ? 'danger' : ''}`}>{trade.trade_type === 'BUY' ? '—' : formatCents(trade.profit_cents)}</td>
                            <td>{trade.note || '—'}</td>
                            <td><div className="header-actions"><button className="text-btn" onClick={() => openTrade(trade)}>编辑</button><button className="text-btn danger-text" onClick={() => deleteTrade(trade.id)}>删除</button></div></td>
                          </tr>
                        ))}
                        {trades.length === 0 && <tr><td colSpan={11} className="empty-cell">{tradeLoading ? '加载中……' : '没有匹配的买入/卖出交易'}</td></tr>}
                      </tbody>
                    </table>
                  </div>
                  <div className="inventory-pagination">
                    <span>共 {tradeCount} 条 · 第 {tradePage} / {totalTradePages} 页</span>
                    <button className="btn small" disabled={tradeLoading || tradePage <= 1} onClick={() => setTradePage(tradePage - 1)}>上一页</button>
                    <button className="btn small" disabled={tradeLoading || tradePage >= totalTradePages} onClick={() => setTradePage(tradePage + 1)}>下一页</button>
                  </div>
                  </>
                )}
                {tab === 'flows' && (
                  <div className="table-wrap">
                    <table className="data-table">
                      <thead><tr><th>日期</th><th>方向</th><th className="num">金额</th><th>类型</th><th>备注</th><th /></tr></thead>
                      <tbody>
                        {flows.map((flow) => (
                          <tr key={flow.id}>
                            <td>{flow.flow_date}</td>
                            <td><span className={`tag ${flow.direction === 'IN' ? 'tag-green' : 'tag-orange'}`}>{flow.direction === 'IN' ? '资金流入' : '资金流出'}</span></td>
                            <td className="num">{formatCents(flow.amount_cents)}</td>
                            <td>{FLOW_LABEL[flow.flow_type] ?? flow.flow_type}</td>
                            <td>{flow.note || '—'}</td>
                            <td><button className="text-btn danger-text" onClick={() => deleteFlow(flow.id)}>删除</button></td>
                          </tr>
                        ))}
                        {flows.length === 0 && <tr><td colSpan={6} className="empty-cell">本年度暂无资金流动日志</td></tr>}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            </>
          )}
        </div>
      </div>

      {showCustomerForm && (
        <div className="modal-backdrop"><div className="modal small-modal">
          <div className="modal-header"><h2>新增客户公司</h2><button className="icon-btn" onClick={() => setShowCustomerForm(false)}>×</button></div>
          <div className="form-grid">
            <label><span>客户编码 *</span><SuggestionInput ledgerId={ledgerId} field="customer_code" value={customerForm.code} onValueChange={(value) => setCustomerForm({ ...customerForm, code: value })} placeholder="如 KH001" /></label>
            <label><span>客户公司名称 *</span><SuggestionInput ledgerId={ledgerId} field="customer_name" value={customerForm.name} onValueChange={(value) => setCustomerForm({ ...customerForm, name: value })} /></label>
            <label><span>联系人</span><SuggestionInput ledgerId={ledgerId} field="contact_name" value={customerForm.contact_name} onValueChange={(value) => setCustomerForm({ ...customerForm, contact_name: value })} /></label>
            <label><span>联系电话</span><SuggestionInput ledgerId={ledgerId} field="phone" value={customerForm.phone} onValueChange={(value) => setCustomerForm({ ...customerForm, phone: value })} /></label>
          </div>
          <div className="modal-actions"><button className="btn" onClick={() => setShowCustomerForm(false)}>取消</button><button className="btn btn-primary" onClick={submitCustomer}>保存客户</button></div>
        </div></div>
      )}

      {showTradeForm && selectedId && (
        <div className="modal-backdrop"><div className="modal">
          <div className="modal-header"><div><h2>{editingTrade === null ? '记录买入 / 卖出交易' : '编辑交易'}</h2><p>买入增加库存，卖出减少库存。使用一致的产品名称和单位。</p></div><button className="icon-btn" disabled={savingTrade} onClick={() => setShowTradeForm(false)}>×</button></div>
          {tradeError && <div className="alert alert-error" role="alert">{tradeError}</div>}
          <div className="form-grid three-col">
            <label><span>交易日期</span><input type="date" value={tradeForm.trade_date} onChange={(e) => setTradeForm({ ...tradeForm, trade_date: e.target.value })} /></label>
            <label><span>交易类型</span><select value={tradeForm.trade_type} onChange={(e) => setTradeForm({ ...tradeForm, trade_type: e.target.value as 'SELL' | 'BUY' })}><option value="SELL">卖出（销售）</option><option value="BUY">买入（采购）</option></select></label>
            <label><span>产品名称 *</span><SuggestionInput ledgerId={ledgerId} field="product_name" value={tradeForm.product_name} onValueChange={(value) => {
              const matches = stock.filter((row) => row.product_name === value.trim())
              setTradeForm({ ...tradeForm, product_name: value, unit: matches.length === 1 ? matches[0].unit : tradeForm.unit })
            }} placeholder="如 A 产品" /></label>
            <label><span>单位</span><SuggestionInput options={productUnits} value={tradeForm.unit} onValueChange={(unit) => setTradeForm({ ...tradeForm, unit })} placeholder="如 件" /></label>
            <label><span>数量 *</span><input type="number" min="1" step="1" value={tradeForm.quantity} onChange={(e) => setTradeForm({ ...tradeForm, quantity: e.target.value })} /></label>
            <label><span>交易单价（元）*</span><input inputMode="decimal" value={tradeForm.unit_price} onChange={(e) => setTradeForm({ ...tradeForm, unit_price: e.target.value })} placeholder="0.00" /></label>
            <label><span>运输费（元）</span><input inputMode="decimal" value={tradeForm.freight} onChange={(e) => setTradeForm({ ...tradeForm, freight: e.target.value })} /></label>
            <label><span>销售成本（元）{tradeForm.trade_type === 'BUY' ? '（买入不填）' : ''}</span><input inputMode="decimal" disabled={tradeForm.trade_type === 'BUY'} value={tradeForm.trade_type === 'BUY' ? '0.00' : tradeForm.cost} onChange={(e) => setTradeForm({ ...tradeForm, cost: e.target.value })} /></label>
            <label><span>备注</span><SuggestionInput ledgerId={ledgerId} field="trade_note" value={tradeForm.note} onValueChange={(value) => setTradeForm({ ...tradeForm, note: value })} /></label>
          </div>
          <div className="calc-preview">交易总额（预估）：{formatCents(Number(tradeForm.quantity || 0) * (() => { try { return yuanInputToCents(tradeForm.unit_price) } catch { return 0 } })())}</div>
          <div className="modal-actions"><button className="btn" disabled={savingTrade} onClick={() => setShowTradeForm(false)}>取消</button><button className="btn btn-primary" disabled={savingTrade} onClick={submitTrade}>保存交易</button></div>
        </div></div>
      )}

      {showFlowForm && selectedId && (
        <div className="modal-backdrop"><div className="modal small-modal">
          <div className="modal-header"><div><h2>登记资金流动</h2><p>资金流入冲减客户欠款，资金流出冲减我方应付。</p></div><button className="icon-btn" onClick={() => setShowFlowForm(false)}>×</button></div>
          <div className="form-grid">
            <label><span>发生日期</span><input type="date" value={flowForm.flow_date} onChange={(e) => setFlowForm({ ...flowForm, flow_date: e.target.value })} /></label>
            <label><span>方向</span><select value={flowForm.direction} onChange={(e) => setFlowForm({ ...flowForm, direction: e.target.value as 'IN' | 'OUT' })}><option value="IN">资金流入（收款）</option><option value="OUT">资金流出（付款）</option></select></label>
            <label><span>金额（元）*</span><input inputMode="decimal" value={flowForm.amount} onChange={(e) => setFlowForm({ ...flowForm, amount: e.target.value })} placeholder="0.00" /></label>
            <label><span>类型</span><select value={flowForm.flow_type} onChange={(e) => setFlowForm({ ...flowForm, flow_type: e.target.value })}><option value="PAYMENT">货款</option><option value="REFUND">退款</option><option value="ADJUSTMENT">调整</option><option value="OTHER">其他</option></select></label>
            <label className="full"><span>备注</span><SuggestionInput ledgerId={ledgerId} field="cash_flow_note" value={flowForm.note} onValueChange={(value) => setFlowForm({ ...flowForm, note: value })} /></label>
          </div>
          <div className="modal-actions"><button className="btn" onClick={() => setShowFlowForm(false)}>取消</button><button className="btn btn-primary" onClick={submitFlow}>保存流水</button></div>
        </div></div>
      )}
    </div>
  )
}
