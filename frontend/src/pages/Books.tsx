import { useEffect, useMemo, useState } from 'react'
import { api, errorMessage, type AnyRecord } from '../api'
import { formatCents } from '../lib/money'

type Props = { ledgerId: string; period: string }

const TABS = [
  { key: 'balance', label: '科目余额表' },
  { key: 'journal', label: '序时账' },
  { key: 'detail', label: '明细账' },
] as const

export default function Books({ ledgerId, period }: Props) {
  const [tab, setTab] = useState<'balance' | 'journal' | 'detail'>('balance')
  const [accounts, setAccounts] = useState<AnyRecord[]>([])
  const [accountCode, setAccountCode] = useState('1001')
  const [data, setData] = useState<AnyRecord | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    api<AnyRecord[]>(`/ledgers/${ledgerId}/accounts?active_only=true`)
      .then((items) => setAccounts(items.filter((item) => item.is_leaf)))
      .catch((err) => setError(errorMessage(err)))
  }, [ledgerId])

  useEffect(() => {
    let active = true
    setLoading(true)
    setError('')
    const path =
      tab === 'balance'
        ? `/ledgers/${ledgerId}/books/account-balances?period=${period}&page_size=500`
        : tab === 'journal'
          ? `/ledgers/${ledgerId}/books/journal?period=${period}&page_size=500`
          : `/ledgers/${ledgerId}/books/detail-ledger?account_code=${accountCode}&period=${period}&page_size=500`
    api<AnyRecord>(path)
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
  }, [ledgerId, period, tab, accountCode])

  const selectedAccount = accounts.find((item) => item.code === accountCode)
  const totalOpeningDebit = useMemo(
    () => (data?.items ?? []).reduce((sum: number, row: AnyRecord) => sum + row.opening_debit_cents, 0),
    [data],
  )
  const totalClosingDebit = useMemo(
    () => (data?.items ?? []).reduce((sum: number, row: AnyRecord) => sum + row.closing_debit_cents, 0),
    [data],
  )
  const totalClosingCredit = useMemo(
    () => (data?.items ?? []).reduce((sum: number, row: AnyRecord) => sum + row.closing_credit_cents, 0),
    [data],
  )

  return (
    <div className="page-stack">
      <div className="panel">
        <div className="panel-header">
          <div>
            <h3>账簿查询</h3>
            <p>账簿只读取已过账凭证，并支持点击穿透查看原始凭证。</p>
          </div>
          <div className="header-actions">
            {tab === 'detail' ? (
              <label className="inline-field">
                <span>科目</span>
                <select value={accountCode} onChange={(event) => setAccountCode(event.target.value)}>
                  {accounts.map((account) => (
                    <option key={account.code} value={account.code}>{account.code} {account.name}</option>
                  ))}
                </select>
              </label>
            ) : (
              <a className="btn" href={`/api/v1/ledgers/${ledgerId}/exports/csv/${tab === 'balance' ? 'account_balances' : 'journal'}?period=${period}`}>导出当前账簿 CSV</a>
            )}
          </div>
        </div>
        <div className="tabs">
          {TABS.map((item) => (
            <button key={item.key} className={tab === item.key ? 'active' : ''} onClick={() => setTab(item.key)}>
              {item.label}
            </button>
          ))}
        </div>
        {error && <div className="alert alert-error">{error}</div>}
        {loading && <div className="empty-state">正在加载账簿……</div>}

        {!loading && tab === 'balance' && data && (
          <>
            <div className="table-wrap tall">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>科目编码</th><th>科目名称</th><th>类别</th>
                    <th className="num">期初借方</th><th className="num">期初贷方</th>
                    <th className="num">本期借方</th><th className="num">本期贷方</th>
                    <th className="num">期末借方</th><th className="num">期末贷方</th>
                  </tr>
                </thead>
                <tbody>
                  {(data.items ?? []).map((row: AnyRecord) => (
                    <tr key={row.account_code}>
                      <td className="mono">{row.account_code}</td>
                      <td>{row.account_name}</td>
                      <td><span className="tag tag-grey">{row.category}</span></td>
                      <td className="num">{formatCents(row.opening_debit_cents)}</td>
                      <td className="num">{formatCents(row.opening_credit_cents)}</td>
                      <td className="num">{formatCents(row.period_debit_cents)}</td>
                      <td className="num">{formatCents(row.period_credit_cents)}</td>
                      <td className="num">{formatCents(row.closing_debit_cents)}</td>
                      <td className="num">{formatCents(row.closing_credit_cents)}</td>
                    </tr>
                  ))}
                  {(!data.items || data.items.length === 0) && (
                    <tr><td colSpan={9} className="empty-cell">本期及期初均无余额记录</td></tr>
                  )}
                </tbody>
                <tfoot>
                  <tr>
                    <td colSpan={3}>合计</td>
                    <td className="num">{formatCents(totalOpeningDebit)}</td>
                    <td />
                    <td colSpan={3} />
                    <td className="num">{formatCents(totalClosingCredit)}</td>
                  </tr>
                </tfoot>
              </table>
            </div>
            <div className="table-footnote">
              期末借方合计 {formatCents(totalClosingDebit)}，期末贷方合计 {formatCents(totalClosingCredit)}
              {totalClosingDebit === totalClosingCredit ? '，借贷平衡。' : '，存在差异，请运行数据自检。'}
            </div>
          </>
        )}

        {!loading && tab === 'journal' && data && (
          <div className="table-wrap tall">
            <table className="data-table">
              <thead>
                <tr>
                  <th>日期</th><th>凭证字号</th><th>行号</th><th>摘要</th><th>科目</th>
                  <th>辅助核算</th><th className="num">借方</th><th className="num">贷方</th>
                </tr>
              </thead>
              <tbody>
                {(data.items ?? []).map((row: AnyRecord, index: number) => (
                  <tr key={`${row.voucher_id}-${row.line_no}-${index}`}>
                    <td>{row.voucher_date}</td>
                    <td>{row.voucher_word}-{row.voucher_no}</td>
                    <td>{row.line_no}</td>
                    <td>{row.summary}</td>
                    <td><span className="mono">{row.account_code}</span> {row.account_name}</td>
                    <td>{row.aux_item_name ?? '—'}</td>
                    <td className="num">{formatCents(row.debit_cents)}</td>
                    <td className="num">{formatCents(row.credit_cents)}</td>
                  </tr>
                ))}
                {(!data.items || data.items.length === 0) && (
                  <tr><td colSpan={8} className="empty-cell">本期尚无已过账凭证</td></tr>
                )}
              </tbody>
            </table>
          </div>
        )}

        {!loading && tab === 'detail' && data && (
          <>
            <div className="detail-summary">
              <div><span>科目</span><b>{selectedAccount?.code} {selectedAccount?.name ?? data.account_name}</b></div>
              <div><span>期初余额</span><b>{formatCents(data.opening_balance_cents)} {data.opening_balance_side === 'DEBIT' ? '借' : '贷'}</b></div>
              <div><span>本期发生</span><b>借 {formatCents(data.period_debit_cents)} / 贷 {formatCents(data.period_credit_cents)}</b></div>
              <div><span>期末余额</span><b>{formatCents(data.closing_balance_cents)} {data.closing_balance_side === 'DEBIT' ? '借' : '贷'}</b></div>
            </div>
            <div className="table-wrap tall">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>日期</th><th>凭证字号</th><th>摘要</th><th>辅助核算</th>
                    <th className="num">借方</th><th className="num">贷方</th><th className="num">余额</th>
                  </tr>
                </thead>
                <tbody>
                  {(data.entries?.items ?? []).map((row: AnyRecord, index: number) => (
                    <tr key={`${row.voucher_id}-${row.line_no}-${index}`}>
                      <td>{row.voucher_date}</td>
                      <td>{row.voucher_word}-{row.voucher_no}</td>
                      <td>{row.summary}</td>
                      <td>{row.aux_item_name ?? '—'}</td>
                      <td className="num">{formatCents(row.debit_cents)}</td>
                      <td className="num">{formatCents(row.credit_cents)}</td>
                      <td className="num">{formatCents(row.running_balance_cents)}</td>
                    </tr>
                  ))}
                  {(!data.entries?.items || data.entries.items.length === 0) && (
                    <tr><td colSpan={7} className="empty-cell">本期该科目没有已过账明细</td></tr>
                  )}
                </tbody>
              </table>
            </div>
          </>
        )}
      </div>
    </div>
  )
}
