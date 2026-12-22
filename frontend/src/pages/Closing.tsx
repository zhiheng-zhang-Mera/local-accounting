import { useEffect, useState } from 'react'
import { api, errorMessage, type AnyRecord } from '../api'
import { formatCents } from '../lib/money'

type Props = { ledgerId: string; period: string; onNavigate: (page: string) => void }

export default function Closing({ ledgerId, period, onNavigate }: Props) {
  const [periods, setPeriods] = useState<AnyRecord[]>([])
  const [opening, setOpening] = useState<AnyRecord | null>(null)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState('')

  const reload = async () => {
    const [periodList, openingView] = await Promise.all([
      api<AnyRecord[]>(`/ledgers/${ledgerId}/periods`),
      api<AnyRecord>(`/ledgers/${ledgerId}/opening-balances?fiscal_year=${period.slice(0, 4)}`),
    ])
    setPeriods(periodList)
    setOpening(openingView)
  }

  useEffect(() => {
    setError('')
    reload().catch((err) => setError(errorMessage(err)))
  }, [ledgerId, period])

  const current = periods.find((item) => item.period === period)
  const isClosed = Boolean(current?.is_closed)

  const run = async (label: string, action: () => Promise<void>) => {
    setBusy(label)
    setError('')
    setMessage('')
    try {
      await action()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy('')
    }
  }

  const carryForward = () =>
    run('carry', async () => {
      const voucher = await api<AnyRecord>(`/ledgers/${ledgerId}/periods/${period}/carry-forward-profit`, {
        method: 'POST',
        body: JSON.stringify({ actor: '财务主管', voucher_word: '记' }),
      })
      setMessage(`已生成结转损益凭证 ${voucher.voucher_word}-${voucher.voucher_no}（草稿）。请到“凭证管理”审核并过账后再结账。`)
      await reload()
    })

  const closePeriod = () =>
    run('close', async () => {
      await api(`/ledgers/${ledgerId}/periods/${period}/close`, {
        method: 'POST',
        body: JSON.stringify({ actor: '财务主管' }),
      })
      setMessage(`期间 ${period} 已完成结账并锁定。`)
      await reload()
    })

  const reopenPeriod = () =>
    run('reopen', async () => {
      await api(`/ledgers/${ledgerId}/periods/${period}/reopen`, {
        method: 'POST',
        body: JSON.stringify({ actor: '财务主管' }),
      })
      setMessage(`期间 ${period} 已反结账，可以继续调整凭证。`)
      await reload()
    })

  return (
    <div className="page-stack">
      {error && <div className="alert alert-error">{error}</div>}
      {message && <div className="alert alert-success">{message}</div>}
      <div className="two-column">
        <section className="panel">
          <div className="panel-header">
            <div>
              <h3>当前期间：{period}</h3>
              <p>结账前必须完成损益结转、过账全部凭证，并通过期初试算平衡检查。</p>
            </div>
            <span className={`tag ${isClosed ? 'tag-grey' : 'tag-blue'}`}>{isClosed ? '已结账' : '未结账'}</span>
          </div>
          <div className="closing-steps">
            <div className="closing-step">
              <span>1</span>
              <div><b>结转本期损益</b><p>自动生成结转至 3103 本年利润的凭证草稿，仍需审核、过账。</p></div>
              <button className="btn" disabled={Boolean(busy) || isClosed} onClick={carryForward}>结转损益</button>
            </div>
            <div className="closing-step">
              <span>2</span>
              <div><b>检查凭证并过账</b><p>确认本期没有草稿或已审核未过账凭证，报表勾稽一致。</p></div>
              <button className="btn" onClick={() => onNavigate('vouchers')}>去凭证管理</button>
            </div>
            <div className="closing-step">
              <span>3</span>
              <div><b>{isClosed ? '反结账' : '期末结账'}</b><p>{isClosed ? '只能从最新已结账期间逐期反结账，反结账后恢复凭证编辑。' : '结账后本期及之前所有期间锁定，不能新增、修改、删除或反审核凭证。'}</p></div>
              {isClosed ? (
                <button className="btn" disabled={Boolean(busy)} onClick={reopenPeriod}>反结账</button>
              ) : (
                <button className="btn btn-primary" disabled={Boolean(busy)} onClick={closePeriod}>期末结账</button>
              )}
            </div>
          </div>
        </section>
        <section className="panel">
          <div className="panel-header">
            <div>
              <h3>{period.slice(0, 4)} 年年度期初试算平衡</h3>
              <p>年度期初是月度报表与账簿的取数起点。</p>
            </div>
          </div>
          {opening ? (
            <div className="summary-grid three">
              <div><span>借方合计</span><b>{formatCents(opening.summary.debit_total_cents)}</b></div>
              <div><span>贷方合计</span><b>{formatCents(opening.summary.credit_total_cents)}</b></div>
              <div><span>借贷差额</span><b className={opening.summary.balanced ? 'success' : 'danger'}>{formatCents(opening.summary.difference_cents)}</b></div>
            </div>
          ) : <div className="empty-state">正在读取期初余额……</div>}
          <div className="notice-box">
            <b>期末流程说明</b>
            <p>“结转损益”只生成凭证草稿，不会自动过账；请到凭证管理完成审核并过账。存在未结转损益时，直接结账会被系统拦截并提示。</p>
          </div>
        </section>
      </div>

      <section className="panel">
        <div className="panel-header">
          <div>
            <h3>期间状态一览</h3>
            <p>已结账期间及其之前的所有凭证均受保护，必须按逆序逐期反结账。</p>
          </div>
        </div>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr><th>会计期间</th><th>状态</th><th>结账时间</th></tr>
            </thead>
            <tbody>
              {periods.map((item) => (
                <tr key={item.period}>
                  <td className="mono">{item.period}</td>
                  <td><span className={`tag ${item.is_closed ? 'tag-grey' : 'tag-blue'}`}>{item.is_closed ? '已结账' : '未结账'}</span></td>
                  <td>{item.closed_at ?? '—'}</td>
                </tr>
              ))}
              {periods.length === 0 && <tr><td colSpan={3} className="empty-cell">尚无凭证期间；新增凭证或直接结账当前期间后会在此显示</td></tr>}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  )
}
