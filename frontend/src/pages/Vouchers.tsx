import { useEffect, useMemo, useState, type ChangeEvent } from 'react'
import { api, errorMessage, type AnyRecord } from '../api'
import SuggestionInput from '../components/SuggestionInput'
import { centsToYuanInput, formatCents, yuanInputToCents } from '../lib/money'

type Props = { ledgerId: string; period: string }

type LineForm = {
  summary: string
  account_code: string
  aux_item_id: string
  debit: string
  credit: string
  cash_flow_code: string
}

type VoucherForm = {
  id?: number
  editable: boolean
  voucher_date: string
  voucher_word: string
  voucher_no: string
  prepared_by: string
  lines: LineForm[]
}

const STATUS_LABEL: Record<string, string> = { DRAFT: '草稿', AUDITED: '已审核', POSTED: '已记账' }
const STATUS_CLASS: Record<string, string> = { DRAFT: 'tag-grey', AUDITED: 'tag-orange', POSTED: 'tag-green' }

function emptyLine(): LineForm {
  return { summary: '', account_code: '', aux_item_id: '', debit: '', credit: '', cash_flow_code: '' }
}

function safeCents(text: string): number {
  try {
    return yuanInputToCents(text)
  } catch {
    return 0
  }
}

export default function Vouchers({ ledgerId, period }: Props) {
  const [vouchers, setVouchers] = useState<AnyRecord[]>([])
  const [accounts, setAccounts] = useState<AnyRecord[]>([])
  const [auxItems, setAuxItems] = useState<AnyRecord[]>([])
  const [cashFlows, setCashFlows] = useState<AnyRecord[]>([])
  const [templates, setTemplates] = useState<AnyRecord[]>([])
  const [showTemplates, setShowTemplates] = useState(false)
  const [attachments, setAttachments] = useState<AnyRecord[]>([])
  const [statusFilter, setStatusFilter] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [refreshKey, setRefreshKey] = useState(0)
  const [form, setForm] = useState<VoucherForm | null>(null)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    let active = true
    setLoading(true)
    setError('')
    Promise.all([
      api<AnyRecord>(`/ledgers/${ledgerId}/vouchers?period=${period}&page_size=300${statusFilter ? `&status=${statusFilter}` : ''}`),
      api<AnyRecord[]>(`/ledgers/${ledgerId}/accounts?active_only=true`),
      api<AnyRecord[]>(`/ledgers/${ledgerId}/aux-items?active_only=true`),
      api<AnyRecord[]>(`/ledgers/${ledgerId}/cash-flow-items`),
      api<AnyRecord[]>(`/ledgers/${ledgerId}/voucher-templates`),
    ])
      .then(([voucherPage, accountList, auxList, flowList, templateList]) => {
        if (!active) return
        setVouchers(voucherPage.items ?? [])
        setAccounts(accountList.filter((item) => item.is_leaf))
        setAuxItems(auxList)
        setCashFlows(flowList)
        setTemplates(templateList)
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
  }, [ledgerId, period, statusFilter, refreshKey])

  const accountMap = useMemo(() => new Map(accounts.map((item) => [item.code, item])), [accounts])
  const totalDebit = useMemo(
    () => (form?.lines ?? []).reduce((sum, line) => sum + safeCents(line.debit), 0),
    [form],
  )
  const totalCredit = useMemo(
    () => (form?.lines ?? []).reduce((sum, line) => sum + safeCents(line.credit), 0),
    [form],
  )
  const balanced = totalDebit === totalCredit && totalDebit > 0

  const refresh = () => setRefreshKey((value) => value + 1)

  const openNew = () => {
    setMessage('')
    setError('')
    setAttachments([])
    setForm({
      voucher_date: `${period}-01`,
      voucher_word: '记',
      voucher_no: '',
      prepared_by: '财务',
      editable: true,
      lines: [
        { ...emptyLine(), account_code: '1001' },
        { ...emptyLine(), account_code: '3001' },
      ],
    })
  }

  const openFromTemplate = (template: AnyRecord) => {
    setMessage('')
    setError('')
    setAttachments([])
    setShowTemplates(false)
    setForm({
      voucher_date: `${period}-01`,
      voucher_word: '记',
      voucher_no: '',
      prepared_by: '财务',
      editable: true,
      lines: template.lines.map((line: AnyRecord) => ({
        summary: line.summary,
        account_code: line.account_code,
        aux_item_id: line.aux_item_id ? String(line.aux_item_id) : '',
        debit: line.debit_cents ? centsToYuanInput(line.debit_cents) : '',
        credit: line.credit_cents ? centsToYuanInput(line.credit_cents) : '',
        cash_flow_code: line.cash_flow_code ?? '',
      })),
    })
  }

  const openEdit = async (voucher: AnyRecord) => {
    setError('')
    try {
      const detail = await api<AnyRecord>(`/ledgers/${ledgerId}/vouchers/${voucher.id}`)
      const attachmentData = await api<AnyRecord>(`/ledgers/${ledgerId}/vouchers/${voucher.id}/attachments`)
      setAttachments(attachmentData.items ?? [])
      setForm({
        id: detail.id,
        editable: voucher.status === 'DRAFT',
        voucher_date: detail.voucher_date,
        voucher_word: detail.voucher_word,
        voucher_no: String(detail.voucher_no),
        prepared_by: detail.prepared_by,
        lines: detail.lines.map((line: AnyRecord) => ({
          summary: line.summary,
          account_code: line.account_code,
          aux_item_id: line.aux_item_id ? String(line.aux_item_id) : '',
          debit: line.debit_cents ? centsToYuanInput(line.debit_cents) : '',
          credit: line.credit_cents ? centsToYuanInput(line.credit_cents) : '',
          cash_flow_code: line.cash_flow_code ?? '',
        })),
      })
    } catch (err) {
      setError(errorMessage(err))
    }
  }

  const updateLine = (index: number, patch: Partial<LineForm>) => {
    setForm((current) => {
      if (!current) return current
      const lines = current.lines.map((line, i) => (i === index ? { ...line, ...patch } : line))
      return { ...current, lines }
    })
  }

  const saveVoucher = async () => {
    if (!form || !form.editable) return
    setSaving(true)
    setError('')
    setMessage('')
    try {
      const lines = form.lines.map((line) => ({
        summary: line.summary,
        account_code: line.account_code,
        aux_item_id: line.aux_item_id ? Number(line.aux_item_id) : null,
        debit_cents: yuanInputToCents(line.debit),
        credit_cents: yuanInputToCents(line.credit),
        cash_flow_code: line.cash_flow_code || null,
      }))
      if (form.id) {
        await api(`/ledgers/${ledgerId}/vouchers/${form.id}`, {
          method: 'PUT',
          body: JSON.stringify({
            voucher_date: form.voucher_date,
            voucher_word: form.voucher_word,
            voucher_no: Number(form.voucher_no),
            prepared_by: form.prepared_by,
            lines,
          }),
        })
        setMessage('凭证草稿已保存。')
      } else {
        const created = await api<AnyRecord>(`/ledgers/${ledgerId}/vouchers`, {
          method: 'POST',
          body: JSON.stringify({
            voucher_date: form.voucher_date,
            voucher_word: form.voucher_word,
            prepared_by: form.prepared_by,
            ...(form.voucher_no ? { voucher_no: Number(form.voucher_no) } : {}),
            lines,
          }),
        })
        setMessage(`凭证 ${created.voucher_word}-${created.voucher_no} 已保存为草稿。`)
      }
      setForm(null)
      refresh()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  const saveAsTemplate = async () => {
    if (!form || !form.editable) return
    const name = window.prompt('请输入常用凭证模板名称', '')
    if (!name) return
    setError('')
    try {
      const lines = form.lines.map((line) => ({
        summary: line.summary,
        account_code: line.account_code,
        aux_item_id: line.aux_item_id ? Number(line.aux_item_id) : null,
        debit_cents: yuanInputToCents(line.debit),
        credit_cents: yuanInputToCents(line.credit),
        cash_flow_code: line.cash_flow_code || null,
      }))
      const created = await api<AnyRecord>(`/ledgers/${ledgerId}/voucher-templates`, {
        method: 'POST',
        body: JSON.stringify({ name, description: '由凭证界面保存', is_active: true, lines }),
      })
      setTemplates((current) => [...current, created])
      window.alert(`常用凭证模板“${name}”已保存。`)
    } catch (err) {
      setError(errorMessage(err))
    }
  }

  const removeTemplate = async (template: AnyRecord) => {
    if (!window.confirm(`确定删除常用凭证模板“${template.name}”吗？`)) return
    try {
      await api(`/ledgers/${ledgerId}/voucher-templates/${template.id}`, { method: 'DELETE' })
      setTemplates((current) => current.filter((item) => item.id !== template.id))
    } catch (err) {
      setError(errorMessage(err))
    }
  }

  const uploadAttachment = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    if (!file || !form?.id) return
    setError('')
    const formData = new FormData()
    formData.append('file', file)
    try {
      const result = await api<AnyRecord>(`/ledgers/${ledgerId}/vouchers/${form.id}/attachments`, { method: 'POST', body: formData })
      setAttachments(result.items ?? [])
      refresh()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      event.target.value = ''
    }
  }

  const removeAttachment = async (filename: string) => {
    if (!form?.id || !window.confirm(`确定删除附件“${filename}”吗？`)) return
    setError('')
    try {
      await api(`/ledgers/${ledgerId}/vouchers/${form.id}/attachments/${encodeURIComponent(filename)}`, { method: 'DELETE' })
      const attachmentData = await api<AnyRecord>(`/ledgers/${ledgerId}/vouchers/${form.id}/attachments`)
      setAttachments(attachmentData.items ?? [])
      refresh()
    } catch (err) {
      setError(errorMessage(err))
    }
  }

  const doAction = async (voucher: AnyRecord, action: 'audit' | 'unaudit' | 'post' | 'delete' | 'reverse') => {
    setError('')
    setMessage('')
    try {
      if (action === 'delete') {
        if (!window.confirm(`确定删除凭证 ${voucher.voucher_word}-${voucher.voucher_no} 吗？`)) return
        await api(`/ledgers/${ledgerId}/vouchers/${voucher.id}`, { method: 'DELETE' })
        setMessage('草稿凭证已删除。')
      } else {
        const payload: AnyRecord = { actor: '财务主管' }
        if (action === 'post') payload.actor = '记账员'
        if (action === 'reverse') {
          const suggested = voucher.voucher_date >= `${period}-01` ? `${period}-01` : voucher.voucher_date
          const dateInput = window.prompt('请输入红字冲销凭证日期（格式 YYYY-MM-DD，需在未结账期间）', suggested)
          if (!dateInput) return
          payload.voucher_date = dateInput
          payload.summary = `红字冲销 ${voucher.voucher_word}-${voucher.voucher_no}`
        }
        await api(`/ledgers/${ledgerId}/vouchers/${voucher.id}/${action}`, {
          method: 'POST',
          body: JSON.stringify(payload),
        })
        const label: Record<string, string> = {
          audit: '审核', unaudit: '反审核', post: '过账', reverse: '红字冲销',
        }
        setMessage(`凭证 ${voucher.voucher_word}-${voucher.voucher_no} 已${label[action]}。`)
      }
      refresh()
    } catch (err) {
      setError(errorMessage(err))
    }
  }

  const importVouchersFile = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    if (!file) return
    setError('')
    setMessage('')
    const formData = new FormData()
    formData.append('file', file)
    try {
      const result = await api<AnyRecord>(`/ledgers/${ledgerId}/vouchers/import`, { method: 'POST', body: formData })
      setMessage(`凭证 Excel 导入完成：新增 ${result.created} 张草稿凭证。请逐张审核、过账。`)
      refresh()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      event.target.value = ''
    }
  }

  return (
    <div className="page-stack">
      <div className="panel">
        <div className="panel-header">
          <div>
            <h3>凭证管理</h3>
            <p>草稿 → 已审核 → 已记账。已记账凭证不可修改或删除，只能红字冲销或反结账后处理。</p>
          </div>
          <div className="header-actions">
            <label className="inline-field">
              <span>状态</span>
              <select value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}>
                <option value="">全部</option>
                <option value="DRAFT">草稿</option>
                <option value="AUDITED">已审核</option>
                <option value="POSTED">已记账</option>
              </select>
            </label>
            <a className="btn" href={`/api/v1/ledgers/${ledgerId}/vouchers/export?period=${period}${statusFilter ? `&status=${statusFilter}` : ''}`}>导出凭证 Excel</a>
            <label className="btn">导入凭证 Excel<input type="file" accept=".xlsx" className="file-input-hidden" onChange={importVouchersFile} /></label>
            <button className="btn" onClick={() => setShowTemplates(true)}>常用模板（{templates.length}）</button>
            <button className="btn btn-primary" onClick={openNew}>＋ 新增凭证</button>
          </div>
        </div>
        {error && <div className="alert alert-error">{error}</div>}
        {message && <div className="alert alert-success">{message}</div>}
        {loading ? (
          <div className="empty-state">正在加载凭证……</div>
        ) : (
          <div className="table-wrap tall">
            <table className="data-table">
              <thead>
                <tr>
                  <th>日期</th><th>凭证字号</th><th>摘要</th><th>制单人</th>
                  <th className="num">借方合计</th><th>状态</th><th>附件</th><th style={{ width: 260 }}>操作</th>
                </tr>
              </thead>
              <tbody>
                {vouchers.map((voucher) => (
                  <tr key={voucher.id}>
                    <td>{voucher.voucher_date}</td>
                    <td className="mono">{voucher.voucher_word}-{String(voucher.voucher_no).padStart(3, '0')}</td>
                    <td>{voucher.summary || '—'}{voucher.reversal_of_id ? <span className="tag tag-red">红冲</span> : null}</td>
                    <td>{voucher.prepared_by || '—'}</td>
                    <td className="num">{formatCents(voucher.debit_total_cents)}</td>
                    <td><span className={`tag ${STATUS_CLASS[voucher.status]}`}>{STATUS_LABEL[voucher.status]}</span></td>
                    <td>{voucher.attachment_cnt || 0}</td>
                    <td className="action-cell">
                      <button className="text-btn" onClick={() => openEdit(voucher)}>{voucher.status === 'DRAFT' ? '编辑' : '查看'}</button>
                      {voucher.status === 'DRAFT' && <button className="text-btn" onClick={() => doAction(voucher, 'audit')}>审核</button>}
                      {voucher.status === 'DRAFT' && <button className="text-btn danger-text" onClick={() => doAction(voucher, 'delete')}>删除</button>}
                      {voucher.status === 'AUDITED' && <button className="text-btn" onClick={() => doAction(voucher, 'unaudit')}>反审核</button>}
                      {voucher.status === 'AUDITED' && <button className="text-btn primary-text" onClick={() => doAction(voucher, 'post')}>过账</button>}
                      {voucher.status === 'POSTED' && <button className="text-btn" onClick={() => doAction(voucher, 'reverse')}>红字冲销</button>}
                    </td>
                  </tr>
                ))}
                {vouchers.length === 0 && <tr><td colSpan={8} className="empty-cell">本期间暂无凭证，点击“新增凭证”开始记账</td></tr>}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {form && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="凭证编辑">
          <div className="modal voucher-modal">
            <div className="modal-header">
              <div>
                <h2>{form.id ? (form.editable ? '编辑凭证草稿' : '查看凭证') : '新增记账凭证'}</h2>
                <p>{form.editable ? '借贷金额以元录入，系统按整数分保存与计算。' : '当前凭证已审核或已过账，只读查看；如需调整请先反审核，已过账凭证只能红字冲销。'}</p>
              </div>
              <button className="icon-btn" onClick={() => setForm(null)} aria-label="关闭">×</button>
            </div>
            <div className="voucher-meta">
              <label><span>凭证日期</span><input type="date" value={form.voucher_date} onChange={(e) => setForm({ ...form, voucher_date: e.target.value })} /></label>
              <label><span>凭证字</span><select value={form.voucher_word} onChange={(e) => setForm({ ...form, voucher_word: e.target.value })}><option>记</option><option>收</option><option>付</option><option>转</option></select></label>
              <label><span>凭证号</span><input placeholder="自动顺号" value={form.voucher_no} onChange={(e) => setForm({ ...form, voucher_no: e.target.value })} inputMode="numeric" /></label>
              <label><span>制单人</span><SuggestionInput ledgerId={ledgerId} field="prepared_by" value={form.prepared_by} onValueChange={(value) => setForm({ ...form, prepared_by: value })} /></label>
            </div>
            <div className="table-wrap voucher-lines-wrap">
              <table className="data-table voucher-lines">
                <thead>
                  <tr>
                    <th style={{ width: 40 }}>#</th><th style={{ minWidth: 180 }}>摘要</th><th style={{ minWidth: 210 }}>会计科目</th>
                    <th style={{ minWidth: 150 }}>辅助核算</th><th style={{ width: 135 }} className="num">借方金额</th>
                    <th style={{ width: 135 }} className="num">贷方金额</th><th style={{ minWidth: 155 }}>现金流量项目</th><th style={{ width: 44 }} />
                  </tr>
                </thead>
                <tbody>
                  {form.lines.map((line, index) => {
                    const account = accountMap.get(line.account_code)
                    const allowedAux = (account?.aux_types ?? []) as string[]
                    return (
                      <tr key={index}>
                        <td>{index + 1}</td>
                        <td><SuggestionInput ledgerId={ledgerId} field="voucher_summary" value={line.summary} placeholder="请输入摘要" onValueChange={(summary) => updateLine(index, { summary })} /></td>
                        <td>
                          <select value={line.account_code} onChange={(e) => updateLine(index, { account_code: e.target.value, aux_item_id: '' })}>
                            <option value="">请选择末级科目</option>
                            {accounts.map((item) => <option key={item.code} value={item.code}>{item.code} {item.name}</option>)}
                          </select>
                        </td>
                        <td>
                          <select value={line.aux_item_id} onChange={(e) => updateLine(index, { aux_item_id: e.target.value })}>
                            <option value="">{allowedAux.length ? '必须选择辅助项' : '不适用'}</option>
                            {auxItems.filter((item) => allowedAux.includes(item.aux_type)).map((item) => (
                              <option key={item.id} value={item.id}>{item.code} {item.name}</option>
                            ))}
                          </select>
                        </td>
                        <td><input className="money-input" value={line.debit} placeholder="0.00" inputMode="decimal" onChange={(e) => updateLine(index, { debit: e.target.value, credit: e.target.value ? '' : line.credit })} /></td>
                        <td><input className="money-input" value={line.credit} placeholder="0.00" inputMode="decimal" onChange={(e) => updateLine(index, { credit: e.target.value, debit: e.target.value ? '' : line.debit })} /></td>
                        <td>
                          <select value={line.cash_flow_code} onChange={(e) => updateLine(index, { cash_flow_code: e.target.value })}>
                            <option value="">不指定</option>
                            {cashFlows.map((item) => <option key={item.code} value={item.code}>{item.code} {item.name}</option>)}
                          </select>
                        </td>
                        <td><button className="icon-btn small" disabled={form.lines.length <= 2} onClick={() => setForm({ ...form, lines: form.lines.filter((_, i) => i !== index) })} aria-label="删除分录">×</button></td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
            {form.id && (
              <div className="attachment-box">
                <div className="attachment-title">
                  <b>原始凭证附件（{attachments.length}）</b>
                  {form.editable && (
                    <label className="btn small">上传图片 / PDF<input type="file" accept=".png,.jpg,.jpeg,.webp,.pdf" className="file-input-hidden" onChange={uploadAttachment} /></label>
                  )}
                </div>
                {attachments.length === 0 ? (
                  <span className="muted-text">暂无附件；草稿凭证可上传 PNG、JPEG、WebP 图片或 PDF，已审核/已记账凭证附件只读。</span>
                ) : (
                  <div className="attachment-list">
                    {attachments.map((item) => (
                      <span key={item.name}>
                        <a href={`/api/v1/ledgers/${ledgerId}/vouchers/${form.id}/attachments/${encodeURIComponent(item.name)}`} target="_blank" rel="noreferrer">{item.name}</a>
                        {form.editable && <button className="text-btn danger-text" onClick={() => removeAttachment(item.name)}>删除</button>}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            )}
            <div className="voucher-footer">
              <button className="btn" onClick={() => setForm({ ...form, lines: [...form.lines, emptyLine()] })}>＋ 添加分录</button>
              <div className="voucher-totals">
                <span>借方合计 <b>{formatCents(totalDebit)}</b></span>
                <span>贷方合计 <b>{formatCents(totalCredit)}</b></span>
                <span className={balanced ? 'success' : 'danger'}>借贷差额 <b>{formatCents(totalDebit - totalCredit)}</b></span>
              </div>
            </div>
            <div className="modal-actions">
              <button className="btn" onClick={() => setForm(null)}>取消</button>
              {form.editable && <button className="btn" onClick={saveAsTemplate}>存为常用模板</button>}
              {form.editable ? (
                <button className="btn btn-primary" disabled={saving} onClick={saveVoucher}>{saving ? '正在保存……' : '保存为草稿'}</button>
              ) : (
                <button className="btn btn-primary" onClick={() => setForm(null)}>关闭</button>
              )}
            </div>
          </div>
        </div>
      )}

      {showTemplates && (
        <div className="modal-backdrop">
          <div className="modal small-modal">
            <div className="modal-header">
              <div><h2>常用凭证模板</h2><p>用于折旧、工资、固定分录等重复业务；使用模板会打开一张新的凭证草稿。</p></div>
              <button className="icon-btn" onClick={() => setShowTemplates(false)}>×</button>
            </div>
            <div className="template-list">
              {templates.map((template) => (
                <div key={template.id} className="template-item">
                  <div><b>{template.name}</b><span>{template.description || '无说明'} · {template.lines.length} 条分录</span></div>
                  <div>
                    <button className="btn small btn-primary" onClick={() => openFromTemplate(template)}>使用模板</button>
                    <button className="text-btn danger-text" onClick={() => removeTemplate(template)}>删除</button>
                  </div>
                </div>
              ))}
              {templates.length === 0 && <div className="empty-state">暂无常用模板。可在凭证编辑页点击“存为常用模板”保存当前分录。</div>}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
