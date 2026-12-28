import { useEffect, useMemo, useState, type ChangeEvent } from 'react'
import SuggestionInput from '../components/SuggestionInput'
import { api, errorMessage, type AnyRecord } from '../api'
import { centsToYuanInput, formatCents, yuanInputToCents } from '../lib/money'

type Props = { ledgerId: string; period: string; onLedgerChanged: () => void }

const CATEGORY_LABEL: Record<string, string> = {
  ASSET: '资产', LIABILITY: '负债', EQUITY: '所有者权益', COST: '成本', PROFIT_LOSS: '损益',
}
const AUX_LABEL: Record<string, string> = {
  customer: '客户', supplier: '供应商', department: '部门', project: '项目',
}

type OpeningRow = { key: string; code: string; accountName: string; auxName: string; auxId: number }

export default function Settings({ ledgerId, period, onLedgerChanged }: Props) {
  const [tab, setTab] = useState<'opening' | 'accounts' | 'aux'>('opening')
  const [accounts, setAccounts] = useState<AnyRecord[]>([])
  const [auxItems, setAuxItems] = useState<AnyRecord[]>([])
  const [opening, setOpening] = useState<AnyRecord | null>(null)
  const [openingValues, setOpeningValues] = useState<Record<string, string>>({})
  const [search, setSearch] = useState('')
  const [auxSearch, setAuxSearch] = useState('')
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [saving, setSaving] = useState(false)
  const [auxForm, setAuxForm] = useState({ aux_type: 'supplier', code: '', name: '' })
  const fiscalYear = period.slice(0, 4)

  const loadAll = async () => {
    const [accountList, auxList, openingView] = await Promise.all([
      api<AnyRecord[]>(`/ledgers/${ledgerId}/accounts?active_only=false`),
      api<AnyRecord[]>(`/ledgers/${ledgerId}/aux-items?active_only=false`),
      api<AnyRecord>(`/ledgers/${ledgerId}/opening-balances?fiscal_year=${fiscalYear}`),
    ])
    setAccounts(accountList)
    setAuxItems(auxList)
    setOpening(openingView)
    const values: Record<string, string> = {}
    for (const item of openingView.items ?? []) {
      values[`${item.account_code}:${item.aux_item_id ?? 0}`] = centsToYuanInput(item.opening_cents)
    }
    setOpeningValues(values)
  }

  useEffect(() => {
    setError('')
    loadAll().catch((err) => setError(errorMessage(err)))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ledgerId, fiscalYear])

  const openingRows = useMemo(() => {
    const result: OpeningRow[] = []
    const seen = new Set<string>()
    const activeAccounts = accounts.filter((account) => account.is_leaf && account.is_active)
    const activeAux = auxItems.filter((item) => item.is_active)
    for (const account of activeAccounts) {
      const allowed = (account.aux_types ?? []) as string[]
      if (allowed.length === 0) {
        const key = `${account.code}:0`
        result.push({ key, code: account.code, accountName: account.name, auxName: '', auxId: 0 })
        seen.add(key)
      } else {
        for (const aux of activeAux.filter((item) => allowed.includes(item.aux_type))) {
          const key = `${account.code}:${aux.id}`
          result.push({ key, code: account.code, accountName: account.name, auxName: `${AUX_LABEL[aux.aux_type] ?? aux.aux_type} · ${aux.code} ${aux.name}`, auxId: aux.id })
          seen.add(key)
        }
      }
    }
    for (const item of opening?.items ?? []) {
      const key = `${item.account_code}:${item.aux_item_id ?? 0}`
      if (!seen.has(key)) {
        const account = accounts.find((a) => a.code === item.account_code)
        const aux = auxItems.find((a) => a.id === item.aux_item_id)
        result.push({ key, code: item.account_code, accountName: account?.name ?? item.account_code, auxName: aux ? `${AUX_LABEL[aux.aux_type] ?? aux.aux_type} · ${aux.code} ${aux.name}` : '', auxId: item.aux_item_id ?? 0 })
      }
    }
    const keyword = search.trim()
    return result.filter((row) => !keyword || row.code.includes(keyword) || row.accountName.includes(keyword) || row.auxName.includes(keyword))
  }, [accounts, auxItems, opening, search])

  const saveOpening = async () => {
    setSaving(true)
    setError('')
    setMessage('')
    try {
      const items = openingRows
        .filter((row) => (openingValues[row.key] ?? '').trim() !== '')
        .map((row) => ({
          account_code: row.code,
          aux_item_id: row.auxId > 0 ? row.auxId : null,
          opening_cents: yuanInputToCents(openingValues[row.key] ?? ''),
        }))
        .filter((item) => item.opening_cents !== 0)
      const saved = await api<AnyRecord>(`/ledgers/${ledgerId}/opening-balances`, {
        method: 'PUT',
        body: JSON.stringify({ fiscal_year: Number(fiscalYear), items }),
      })
      setOpening(saved)
      setMessage(saved.summary.balanced ? `${fiscalYear} 年年度期初余额已保存，试算平衡。` : `期初余额已保存，但借贷不平衡，差额 ${saved.summary.difference_cents} 分。请调整后再审核或结账。`)
      onLedgerChanged()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  const createAux = async () => {
    setError('')
    setMessage('')
    try {
      if (!auxForm.code.trim() || !auxForm.name.trim()) throw new Error('请填写辅助核算编码和名称')
      const created = await api<AnyRecord>(`/ledgers/${ledgerId}/aux-items`, {
        method: 'POST',
        body: JSON.stringify(auxForm),
      })
      setAuxForm({ aux_type: auxForm.aux_type, code: '', name: '' })
      await loadAll()
      setMessage(`辅助核算“${created.name}”已新增。`)
    } catch (err) {
      setError(errorMessage(err))
    }
  }

  const importAccountsFile = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    if (!file) return
    setError('')
    setMessage('')
    const formData = new FormData()
    formData.append('file', file)
    try {
      const result = await api<AnyRecord>(`/ledgers/${ledgerId}/accounts/import`, { method: 'POST', body: formData })
      await loadAll()
      setMessage(`科目 Excel 导入完成：新增 ${result.created} 个，更新 ${result.updated} 个，跳过 ${result.skipped} 个。`)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      event.target.value = ''
    }
  }

  const filteredAccounts = accounts.filter((account) => {
    const keyword = search.trim()
    return !keyword || account.code.includes(keyword) || account.name.includes(keyword)
  })
  const filteredAux = auxItems.filter((item) => {
    const keyword = auxSearch.trim()
    return !keyword || item.code.includes(keyword) || item.name.includes(keyword) || (AUX_LABEL[item.aux_type] ?? '').includes(keyword)
  })

  return (
    <div className="page-stack">
      {error && <div className="alert alert-error">{error}</div>}
      {message && <div className="alert alert-success">{message}</div>}
      <div className="panel">
        <div className="panel-header">
          <div><h3>基础资料与期初设置</h3><p>期初余额按年度维护，金额以元录入、以整数分保存；修改期初会同步重建月度期初快照来源。</p></div>
        </div>
        <div className="tabs">
          <button className={tab === 'opening' ? 'active' : ''} onClick={() => setTab('opening')}>期初余额</button>
          <button className={tab === 'accounts' ? 'active' : ''} onClick={() => setTab('accounts')}>会计科目</button>
          <button className={tab === 'aux' ? 'active' : ''} onClick={() => setTab('aux')}>辅助核算</button>
        </div>

        {tab === 'opening' && (
          <>
            <div className="toolbar-row">
              <label className="inline-field"><span>会计年度</span><b>{fiscalYear} 年</b></label>
              <label className="inline-field grow"><span>筛选科目</span><input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="输入科目编码、名称或辅助项" /></label>
              <div className="opening-summary">
                <span>借方 <b>{formatCents(opening?.summary?.debit_total_cents ?? 0)}</b></span>
                <span>贷方 <b>{formatCents(opening?.summary?.credit_total_cents ?? 0)}</b></span>
                <span className={opening?.summary?.balanced ? 'success' : 'danger'}>{opening?.summary?.balanced ? '试算平衡' : '尚未平衡'}</span>
              </div>
              <button className="btn btn-primary" disabled={saving} onClick={saveOpening}>{saving ? '保存中……' : '保存期初余额'}</button>
            </div>
            <div className="table-wrap tall">
              <table className="data-table opening-table">
                <thead><tr><th>科目编码</th><th>科目名称</th><th>辅助核算项</th><th style={{ width: 200 }} className="num">期初余额（按科目正常方向，元）</th></tr></thead>
                <tbody>
                  {openingRows.map((row) => (
                    <tr key={row.key}>
                      <td className="mono">{row.code}</td>
                      <td>{row.accountName}</td>
                      <td>{row.auxName || '—'}</td>
                      <td><input className="money-input" inputMode="decimal" value={openingValues[row.key] ?? ''} placeholder="0.00" onChange={(e) => setOpeningValues({ ...openingValues, [row.key]: e.target.value })} /></td>
                    </tr>
                  ))}
                  {openingRows.length === 0 && <tr><td colSpan={4} className="empty-cell">没有匹配的科目或缺少对应辅助核算档案</td></tr>}
                </tbody>
              </table>
            </div>
            <div className="table-footnote">
              资产、成本、费用类科目余额填借方正数；负债、权益、收入类科目余额填贷方正数。带辅助核算的科目需先建立相应辅助项，再按辅助项分别录入。
            </div>
          </>
        )}

        {tab === 'accounts' && (
          <>
            <div className="toolbar-row">
              <label className="inline-field grow"><span>搜索科目</span><input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="科目编码或名称" /></label>
              <span className="muted-text">共 {filteredAccounts.length} 个科目（含明细）</span>
              <a className="btn" href={`/api/v1/ledgers/${ledgerId}/accounts/export`}>导出科目 Excel</a>
              <label className="btn">导入科目 Excel<input type="file" accept=".xlsx" className="file-input-hidden" onChange={importAccountsFile} /></label>
            </div>
            <div className="table-wrap tall">
              <table className="data-table">
                <thead><tr><th>编码</th><th>科目名称</th><th>上级</th><th>类别</th><th>方向</th><th>末级</th><th>辅助核算</th><th>状态</th></tr></thead>
                <tbody>
                  {filteredAccounts.map((account) => (
                    <tr key={account.code}>
                      <td className="mono">{account.code}</td><td style={{ paddingLeft: account.parent_code ? 22 : 10 }}>{account.name}</td>
                      <td>{account.parent_code ?? '—'}</td><td>{CATEGORY_LABEL[account.category] ?? account.category}</td>
                      <td>{account.direction === 1 ? '借' : '贷'}</td><td>{account.is_leaf ? '是' : '否'}</td>
                      <td>{account.aux_types.length ? account.aux_types.map((t: string) => AUX_LABEL[t] ?? t).join('、') : '—'}</td>
                      <td><span className={`tag ${account.is_active ? 'tag-green' : 'tag-grey'}`}>{account.is_active ? '启用' : '停用'}</span></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}

        {tab === 'aux' && (
          <>
            <div className="toolbar-row">
              <label className="inline-field grow"><span>搜索档案</span><input value={auxSearch} onChange={(e) => setAuxSearch(e.target.value)} placeholder="编码、名称或类型" /></label>
              <div className="inline-add">
                <select value={auxForm.aux_type} onChange={(e) => setAuxForm({ ...auxForm, aux_type: e.target.value })}>
                  <option value="customer">客户</option><option value="supplier">供应商</option><option value="department">部门</option><option value="project">项目</option>
                </select>
                <SuggestionInput key={`${auxForm.aux_type}-code`} placeholder="编码" options={auxItems.filter((item) => item.aux_type === auxForm.aux_type).map((item) => item.code)} value={auxForm.code} onValueChange={(value) => setAuxForm({ ...auxForm, code: value })} />
                <SuggestionInput key={`${auxForm.aux_type}-name`} placeholder="名称" options={auxItems.filter((item) => item.aux_type === auxForm.aux_type).map((item) => item.name)} value={auxForm.name} onValueChange={(value) => setAuxForm({ ...auxForm, name: value })} />
                <button className="btn btn-primary" onClick={createAux}>＋ 新增档案</button>
              </div>
            </div>
            <div className="table-wrap tall">
              <table className="data-table">
                <thead><tr><th>ID</th><th>类型</th><th>编码</th><th>名称</th><th>状态</th></tr></thead>
                <tbody>
                  {filteredAux.map((item) => (
                    <tr key={item.id}><td>{item.id}</td><td>{AUX_LABEL[item.aux_type] ?? item.aux_type}</td><td className="mono">{item.code}</td><td>{item.name}</td><td><span className={`tag ${item.is_active ? 'tag-green' : 'tag-grey'}`}>{item.is_active ? '启用' : '停用'}</span></td></tr>
                  ))}
                  {filteredAux.length === 0 && <tr><td colSpan={5} className="empty-cell">暂无辅助核算档案</td></tr>}
                </tbody>
              </table>
            </div>
          </>
        )}
      </div>
    </div>
  )
}
