import { useEffect, useState } from 'react'
import { api, errorMessage, type AnyRecord } from '../api'
import { formatCents } from '../lib/money'

type Props = { ledgerId: string; period: string }

const REPORTS = [
  { key: 'balance_sheet', label: '资产负债表' },
  { key: 'income_statement', label: '利润表' },
  { key: 'cash_flow_statement', label: '现金流量表' },
] as const

export default function Reports({ ledgerId, period }: Props) {
  const [reportId, setReportId] = useState<(typeof REPORTS)[number]['key']>('balance_sheet')
  const [data, setData] = useState<AnyRecord | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    setLoading(true)
    setError('')
    api<AnyRecord>(`/ledgers/${ledgerId}/reports/${reportId.replace(/_/g, '-')}?period=${period}`)
      .then((result) => {
        if (active) setData(result)
      })
      .catch((err) => {
        if (active) {
          setData(null)
          setError(errorMessage(err))
        }
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [ledgerId, period, reportId])

  const visibleChecks = (data?.checks ?? []).filter((check: AnyRecord) => check.default_visible)
  const exportHref = `/api/v1/ledgers/${ledgerId}/reports/${reportId}/export?period=${period}`

  return (
    <div className="page-stack">
      <div className="panel">
        <div className="panel-header">
          <div>
            <h3>财务报表</h3>
            <p>按《小企业会计准则》从年度期初余额与已过账凭证全量重算，不读取缓存余额。</p>
          </div>
          <div className="header-actions">
            <a className="btn" href={`/api/v1/ledgers/${ledgerId}/exports/csv/${reportId}?period=${period}`}>导出 CSV</a>
            <a className="btn" href={exportHref}>导出 Excel</a>
          </div>
        </div>
        <div className="tabs">
          {REPORTS.map((item) => (
            <button key={item.key} className={reportId === item.key ? 'active' : ''} onClick={() => setReportId(item.key)}>
              {item.label}
            </button>
          ))}
        </div>
        {error && <div className="alert alert-error">{error}</div>}
        {loading && <div className="empty-state">正在生成报表……</div>}
        {!loading && data && (
          <>
            <div className="report-heading">
              <div>
                <h2>{data.title}</h2>
                <span>{data.form_code} · 会计期间 {data.period}</span>
              </div>
              <span className="unit-tag">单位：元</span>
            </div>
            <div className="table-wrap tall">
              <table className="data-table report-table">
                <thead>
                  <tr>
                    <th style={{ width: 58 }}>行次</th>
                    <th>项目</th>
                    <th className="num">{data.primary_heading}</th>
                    <th className="num">{data.secondary_heading}</th>
                  </tr>
                </thead>
                <tbody>
                  {data.rows.map((row: AnyRecord, index: number) => (
                    <tr key={`${row.line_no}-${index}`} className={`report-kind-${row.kind}`}>
                      <td className="mono">{row.line_no}</td>
                      <td>
                        {row.label}
                        {row.side ? <span className="side-tag">{row.side === 'asset' ? '资产' : '负债及权益'}</span> : null}
                      </td>
                      <td className="num">{formatCents(row.primary_cents)}</td>
                      <td className="num">{formatCents(row.secondary_cents)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {visibleChecks.length > 0 && (
              <div className="check-list">
                {visibleChecks.map((check: AnyRecord, index: number) => (
                  <span key={`${check.code}-${check.column}-${index}`} className={check.passed ? 'check-ok' : 'check-bad'}>
                    {check.passed ? '✓' : '!'} {check.label}（{check.column === 'primary' ? '主列' : '次列'}）差额 {formatCents(check.difference_cents)}
                  </span>
                ))}
              </div>
            )}
          </>
        )}
      </div>
    </div>
  )
}
