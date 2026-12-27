import { useEffect, useState } from 'react'
import { api, errorMessage, type AnyRecord } from '../api'
import { formatCents } from '../lib/money'
import EmptyGuide from '../components/EmptyGuide'

type Props = { ledgerId: string; period: string; onNavigate: (page: string) => void }

const REPORTS = [
  { key: 'balance_sheet', label: '资产负债表' },
  { key: 'income_statement', label: '利润表' },
  { key: 'cash_flow_statement', label: '现金流量表' },
] as const

export default function Reports({ ledgerId, period, onNavigate }: Props) {
  const [reportId, setReportId] = useState<(typeof REPORTS)[number]['key']>('balance_sheet')
  const [data, setData] = useState<AnyRecord | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [refreshKey, setRefreshKey] = useState(0)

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
  }, [ledgerId, period, reportId, refreshKey])

  const visibleChecks = (data?.checks ?? []).filter((check: AnyRecord) => check.default_visible)
  const hasReportData = (data?.rows ?? []).some(
    (row: AnyRecord) => Number(row.primary_cents) !== 0 || Number(row.secondary_cents) !== 0,
  )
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
        {error && (
          <div className="alert alert-error">
            <span>{error}</span>
            <button className="btn small" onClick={() => setRefreshKey((value) => value + 1)}>重新加载</button>
          </div>
        )}
        {loading && <div className="empty-state">正在生成报表……</div>}
        {!loading && error && !data && (
          <EmptyGuide
            description="目前没有读取到报表数据。请确认账套已经创建、会计期间选择正确，然后先提供期初余额或本期已过账凭证信息，报表会自动生成。"
          >
            <button className="btn btn-primary" onClick={() => onNavigate('settings')}>去录入期初余额</button>
            <button className="btn" onClick={() => onNavigate('vouchers')}>去新增凭证</button>
            <button className="btn" onClick={() => setRefreshKey((value) => value + 1)}>重新加载</button>
          </EmptyGuide>
        )}
        {!loading && data && !hasReportData && (
          <EmptyGuide
            description={`${period} 期间目前为空，尚未读取到有余额或发生额的报表数据。请先提供期初余额信息，或在凭证管理录入本期业务并完成审核、过账；有数据后报表会自动显示。`}
          >
            <button className="btn btn-primary" onClick={() => onNavigate('settings')}>去录入期初余额</button>
            <button className="btn" onClick={() => onNavigate('vouchers')}>去新增凭证</button>
          </EmptyGuide>
        )}
        {!loading && data && hasReportData && (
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
