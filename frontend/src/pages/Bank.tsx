import { useEffect, useMemo, useState, type ChangeEvent } from 'react'
import { api, errorMessage, type AnyRecord } from '../api'
import { formatCents } from '../lib/money'

type Props = { ledgerId: string; period: string; onNavigate: (page: string) => void }

const BANK_ROOTS = ['1001', '1002', '1012']

export default function Bank({ ledgerId, period, onNavigate }: Props) {
  const [accounts, setAccounts] = useState<AnyRecord[]>([])
  const [auxItems, setAuxItems] = useState<AnyRecord[]>([])
  const [cashFlows, setCashFlows] = useState<AnyRecord[]>([])
  const [statements, setStatements] = useState<AnyRecord[]>([])
  const [bankAccount, setBankAccount] = useState('100201')
  const [file, setFile] = useState<File | null>(null)
  const [selected, setSelected] = useState<number[]>([])
  const [counterAccount, setCounterAccount] = useState('')
  const [counterAux, setCounterAux] = useState('')
  const [cashFlowCode, setCashFlowCode] = useState('')
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')

  const loadStatements = async () => {
    const page = await api<AnyRecord>(`/ledgers/${ledgerId}/bank-statements?page_size=500`)
    const filtered = (page.items ?? []).filter((item: AnyRecord) => item.tx_date.startsWith(period))
    setStatements(filtered)
    setSelected((current) => current.filter((id) => filtered.some((item: AnyRecord) => item.id === id && !item.linked_voucher_id)))
  }

  useEffect(() => {
    setError('')
    Promise.all([
      api<AnyRecord[]>(`/ledgers/${ledgerId}/accounts?active_only=true`),
      api<AnyRecord[]>(`/ledgers/${ledgerId}/aux-items?active_only=true`),
      api<AnyRecord[]>(`/ledgers/${ledgerId}/cash-flow-items`),
    ])
      .then(([accountList, auxList, flowList]) => {
        setAccounts(accountList.filter((item) => item.is_leaf))
        setAuxItems(auxList)
        setCashFlows(flowList)
        const bankLeaves = accountList.filter((item) => item.is_leaf && BANK_ROOTS.some((root) => item.code.startsWith(root)))
        if (bankLeaves.length > 0 && !bankLeaves.some((item) => item.code === bankAccount)) setBankAccount(bankLeaves[0].code)
      })
      .catch((err) => setError(errorMessage(err)))
    loadStatements().catch((err) => setError(errorMessage(err)))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ledgerId, period])

  const bankLeaves = useMemo(
    () => accounts.filter((item) => BANK_ROOTS.some((root) => item.code.startsWith(root))),
    [accounts],
  )
  const counterAccountInfo = accounts.find((item) => item.code === counterAccount)
  const requiredAux = (counterAccountInfo?.aux_types ?? []) as string[]
  const unlinkedStatements = statements.filter((item) => !item.linked_voucher_id)

  const chooseFile = (event: ChangeEvent<HTMLInputElement>) => {
    setFile(event.target.files?.[0] ?? null)
    setError('')
    setMessage('')
  }

  const importFile = async () => {
    if (!file) {
      setError('请先选择银行流水 CSV 或 XLSX 文件')
      return
    }
    setBusy('import')
    setError('')
    setMessage('')
    try {
      const formData = new FormData()
      formData.append('file', file)
      formData.append('account_code', bankAccount)
      const result = await api<AnyRecord>(`/ledgers/${ledgerId}/bank-statements/import`, { method: 'POST', body: formData })
      setMessage(`已导入 ${result.total_rows} 条银行流水（批次 ${result.batch_id}），请勾选流水并批量生成凭证草稿。`)
      setFile(null)
      await loadStatements()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy('')
    }
  }

  const toggle = (id: number) => {
    setSelected((current) => current.includes(id) ? current.filter((item) => item !== id) : [...current, id])
  }

  const generate = async () => {
    if (selected.length === 0) {
      setError('请先勾选至少一条未生成凭证的银行流水')
      return
    }
    if (!counterAccount) {
      setError('请选择对方科目')
      return
    }
    if (requiredAux.length > 0 && !counterAux) {
      setError(`对方科目需要${requiredAux.join('/')}辅助核算，请选择辅助核算项`)
      return
    }
    setBusy('generate')
    setError('')
    setMessage('')
    try {
      const result = await api<AnyRecord>(`/ledgers/${ledgerId}/bank-statements/generate-vouchers`, {
        method: 'POST',
        body: JSON.stringify({
          actor: '出纳',
          items: selected.map((statementId) => ({
            statement_id: statementId,
            counter_account_code: counterAccount,
            counter_aux_item_id: counterAux ? Number(counterAux) : null,
            cash_flow_code: cashFlowCode || null,
          })),
        }),
      })
      const count = result.vouchers?.length ?? selected.length
      setMessage(`已批量生成 ${count} 张凭证草稿，请到“凭证管理”逐张审核并过账。`)
      setSelected([])
      await loadStatements()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy('')
    }
  }

  return (
    <div className="page-stack">
      {error && <div className="alert alert-error">{error}</div>}
      {message && <div className="alert alert-success">{message}<button className="link-button" onClick={() => onNavigate('vouchers')}>去凭证管理 →</button></div>}
      <div className="two-column">
        <section className="panel">
          <div className="panel-header"><div><h3>导入银行流水</h3><p>支持 CSV 与 XLSX；每行含交易日期、对方户名、摘要、金额（正数流入、负数流出，元为单位，最多两位小数）。</p></div></div>
          <div className="form-grid">
            <label><span>入账现金/银行科目</span>
              <select value={bankAccount} onChange={(e) => setBankAccount(e.target.value)}>
                {bankLeaves.map((item) => <option key={item.code} value={item.code}>{item.code} {item.name}</option>)}
              </select>
            </label>
            <label><span>流水文件（.csv / .xlsx）</span><input type="file" accept=".csv,.xlsx" onChange={chooseFile} /></label>
          </div>
          <div className="security-actions" style={{ marginTop: 12 }}>
            <button className="btn btn-primary" disabled={busy === 'import'} onClick={importFile}>{busy === 'import' ? '正在导入……' : '导入流水并暂存'}</button>
            <a className="btn" download="银行流水导入模板.csv" href={`data:text/csv;charset=utf-8,${encodeURIComponent('tx_date,counterparty,summary,amount\r\n2026-12-05,示例客户,销售商品收款,1000.00\r\n2026-12-08,示例供应商,采购付款,-500.00\r\n')}`}>下载 CSV 模板</a>
          </div>
          <div className="notice-box"><b>导入规则</b><p>表头必须是 tx_date,counterparty,summary,amount；日期 YYYY-MM-DD；CSV 使用 UTF-8 编码；金额不允许为 0，非法行会导致整批不导入。允许同一文件重复导入，不会自动去重。</p></div>
        </section>
        <section className="panel">
          <div className="panel-header"><div><h3>批量生成凭证草稿</h3><p>对勾选的流水使用同一对方科目和现金流项目生成 DRAFT 凭证，全部在一个事务内完成。</p></div></div>
          <div className="form-grid three-col">
            <label><span>对方科目 *</span>
              <select value={counterAccount} onChange={(e) => { setCounterAccount(e.target.value); setCounterAux('') }}>
                <option value="">请选择末级科目</option>
                {accounts.map((item) => <option key={item.code} value={item.code}>{item.code} {item.name}</option>)}
              </select>
            </label>
            <label><span>对方辅助核算{requiredAux.length ? ' *' : ''}</span>
              <select value={counterAux} disabled={requiredAux.length === 0} onChange={(e) => setCounterAux(e.target.value)}>
                <option value="">{requiredAux.length ? '必须选择' : '不适用'}</option>
                {auxItems.filter((item) => requiredAux.includes(item.aux_type)).map((item) => <option key={item.id} value={item.id}>{item.code} {item.name}</option>)}
              </select>
            </label>
            <label><span>现金流量项目（非现金对方必填）</span>
              <select value={cashFlowCode} onChange={(e) => setCashFlowCode(e.target.value)}>
                <option value="">不指定</option>
                {cashFlows.map((item) => <option key={item.code} value={item.code}>{item.code} {item.name}</option>)}
              </select>
            </label>
          </div>
          <div className="security-actions" style={{ marginTop: 12 }}>
            <button className="btn btn-primary" disabled={busy === 'generate' || selected.length === 0} onClick={generate}>{busy === 'generate' ? '正在生成……' : `批量生成草稿（已选 ${selected.length} 条）`}</button>
            <button className="btn" onClick={() => setSelected(unlinkedStatements.map((item) => item.id))}>全选未生成流水</button>
            <button className="btn" onClick={() => setSelected([])}>清空选择</button>
          </div>
        </section>
      </div>
      <section className="panel">
        <div className="panel-header"><div><h3>{period} 银行/现金流水</h3><p>共 {statements.length} 条，其中 {statements.filter((item) => !item.linked_voucher_id).length} 条尚未生成凭证。</p></div></div>
        <div className="table-wrap tall">
          <table className="data-table">
            <thead><tr><th style={{ width: 36 }} /><th>交易日期</th><th>入账科目</th><th>对方户名</th><th>摘要</th><th className="num">金额</th><th>凭证状态</th></tr></thead>
            <tbody>
              {statements.map((item) => (
                <tr key={item.id}>
                  <td><input type="checkbox" checked={selected.includes(item.id)} disabled={Boolean(item.linked_voucher_id)} onChange={() => toggle(item.id)} aria-label={`选择流水 ${item.id}`} /></td>
                  <td>{item.tx_date}</td>
                  <td className="mono">{item.account_code}</td>
                  <td>{item.counterparty || '—'}</td>
                  <td>{item.summary || '—'}</td>
                  <td className={`num ${item.amount_cents < 0 ? 'danger' : 'success'}`}>{formatCents(item.amount_cents)}</td>
                  <td>{item.linked_voucher_id ? <button className="text-btn" onClick={() => onNavigate('vouchers')}>已生成凭证 #{item.linked_voucher_id}</button> : <span className="tag tag-orange">待生成</span>}</td>
                </tr>
              ))}
              {statements.length === 0 && <tr><td colSpan={7} className="empty-cell">本期暂无银行流水，请先导入 CSV 或 Excel</td></tr>}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  )
}
