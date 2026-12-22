import { useEffect, useState } from 'react'
import { api, errorMessage, type AnyRecord } from '../api'

type Props = { ledgerId: string }

const ACTION_LABEL: Record<string, string> = {
  VOUCHER_CREATE: '新增凭证', VOUCHER_UPDATE: '修改凭证', VOUCHER_DELETE: '删除凭证',
  VOUCHER_AUDIT: '审核凭证', VOUCHER_UNAUDIT: '反审核凭证', VOUCHER_POST: '过账凭证',
  VOUCHER_REVERSE: '红字冲销', PERIOD_CLOSE: '期末结账', PERIOD_REOPEN: '反结账',
  OPENING_REPLACE: '保存期初余额', CUSTOMER_CREATE: '新增客户公司',
  CUSTOMER_TRADE_CREATE: '新增客户交易', CUSTOMER_TRADE_DELETE: '删除客户交易',
  CUSTOMER_CASH_FLOW_CREATE: '登记资金流水', CUSTOMER_CASH_FLOW_DELETE: '删除资金流水',
}

export default function Operations({ ledgerId }: Props) {
  const [logs, setLogs] = useState<AnyRecord[]>([])
  const [result, setResult] = useState<AnyRecord | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const loadLogs = () =>
    api<AnyRecord>(`/ledgers/${ledgerId}/audit-logs?page_size=40`)
      .then((page) => setLogs(page.items ?? []))
      .catch((err) => setError(errorMessage(err)))

  useEffect(() => {
    loadLogs()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ledgerId])

  const verify = async () => {
    setBusy(true)
    setError('')
    try {
      const data = await api<AnyRecord>(`/ledgers/${ledgerId}/verify`, { method: 'POST' })
      setResult(data)
      await loadLogs()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="page-stack">
      {error && <div className="alert alert-error">{error}</div>}
      <div className="two-column">
        <section className="panel">
          <div className="panel-header"><div><h3>数据安全与账务自检</h3><p>全库检查凭证借贷平衡、科目末级、客户持续总额与数据库完整性。</p></div></div>
          <div className="security-actions">
            <button className="btn btn-primary" disabled={busy} onClick={verify}>{busy ? '正在检查……' : '运行账务一致性自检'}</button>
            <a className="btn" href={`/api/v1/ledgers/${ledgerId}/backup`}>下载账套备份（含附件）</a>
          </div>
          {result && (
            <div className={`verify-result ${result.ok ? 'verify-ok' : 'verify-bad'}`}>
              <strong>{result.ok ? '✓ 账务数据一致，自检通过' : `发现 ${result.issues.length} 项异常`}</strong>
              <span>检查时间：{result.checked_at}</span>
              {result.issues.map((issue: AnyRecord, index: number) => (
                <p key={index}><b>{issue.code}</b> · {issue.message}</p>
              ))}
            </div>
          )}
          <div className="notice-box">
            <b>备份说明</b>
            <p>备份包包含单个账套数据库的一致性快照与对应附件目录；数据不出本机。建议结账或重大调整前先下载备份。</p>
          </div>
        </section>
        <section className="panel">
          <div className="panel-header"><div><h3>操作日志</h3><p>审核、过账、删除凭证、结账/反结账等关键操作全程留痕。</p></div></div>
          <div className="audit-list">
            {logs.map((log) => (
              <div key={log.id} className="audit-item">
                <span>{ACTION_LABEL[log.action] ?? log.action}</span>
                <p>{log.entity_type} #{log.entity_id} {log.period ? `· ${log.period}` : ''} · {log.actor || '系统'}</p>
                <time>{log.occurred_at}</time>
              </div>
            ))}
            {logs.length === 0 && <div className="empty-state">暂无操作日志</div>}
          </div>
        </section>
      </div>
    </div>
  )
}
