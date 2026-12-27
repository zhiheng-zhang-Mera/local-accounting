import { useEffect, useMemo, useState } from 'react'
import { api, errorMessage, type AnyRecord } from '../api'
import { formatCents } from '../lib/money'
import EmptyGuide from '../components/EmptyGuide'

type Props = { ledgerId: string; period: string; onNavigate: (page: string) => void }

const TABS = [
  { key: 'balance', label: '科目余额表' },
  { key: 'journal', label: '序时账' },
  { key: 'detail', label: '明细账' },
] as const

export default function Books({ ledgerId, period, onNavigate }: Props) {
  const [tab, setTab] = useState<'balance' | 'journal' | 'detail'>('balance')
  const [accounts, setAccounts] = useState<AnyRecord[]>([])
  const [accountCode, setAccountCode] = useState('1001')
  const [data, setData] = useState<AnyRecord | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [refreshKey, setRefreshKey] = useState(0)

  useEffect(() => {
    api<AnyRecord[]>(`/ledgers/${ledgerId}/accounts?active_only=true`)
      .then((items) => setAccounts(items.filter((item) => item.is_leaf)))
      .catch((err) => setError(errorMessage(err)))
  }, [ledgerId, refreshKey])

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
  }, [ledgerId, period, tab, accountCode, refreshKey])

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
        {error && (
          <div className="alert alert-error">
            <span>{error}</span>
            <button className="btn small" onClick={() => setRefreshKey((value) => value + 1)}>重新加载</button>
          </div>
        )}
        {loading && <div className="empty-state">正在加载账簿……</div>}
        {!loading && error && !data && (
          <EmptyGuide
            description={`${period} 目前没有读取到账簿数据。请确认账套已经创建、会计期间选择正确，然后先提供期初余额或本期已过账凭证信息，账簿会自动生成。`}
          >
            <button className="btn btn-primary" onClick={() => onNavigate('settings')}>去录入期初余额</button>
            <button className="btn" onClick={() => onNavigate('vouchers')}>去新增凭证</button>
            <button className="btn" onClick={() => setRefreshKey((value) => value + 1)}>重新加载</button>
          </EmptyGuide>
        )}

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
                    <tr>
                      <td colSpan={9}>
                        <EmptyGuide
                          description={`${period} 目前为空，本期及期初都没有余额记录。请提供期初余额信息，或录入本期业务凭证并完成审核、过账；保存后这里会自动生成科目余额表。`}
                        >
                          <button className="btn btn-primary" onClick={() => onNavigate('settings')}>去录入期初余额</button>
                          <button className="btn" onClick={() => onNavigate('vouchers')}>去新增凭证</button>
                        </EmptyGuide>
                      </td>
                    </tr>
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
                  <tr>
                    <td colSpan={8}>
                      <EmptyGuide
                        description={`${period} 目前为空。请先在凭证管理提供业务信息（日期、摘要、科目、借方或贷方金额、必要的辅助核算和现金流量项目），保存并完成审核、过账后，这里会自动显示序时账。`}
                      >
                        <button className="btn btn-primary" onClick={() => onNavigate('vouchers')}>去新增凭证</button>
                        <button className="btn" onClick={() => onNavigate('settings')}>先录入期初余额</button>
                      </EmptyGuide>
                    </td>
                  </tr>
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
                    <tr>
                      <td colSpan={7}>
                        <EmptyGuide
                          description={`${period} 该科目目前为空，没有已过账明细。请先在凭证管理提供涉及该科目的业务信息，完成审核并过账后，这里会自动显示明细账。`}
                        >
                          <button className="btn btn-primary" onClick={() => onNavigate('vouchers')}>去新增凭证</button>
                          <button className="btn" onClick={() => onNavigate('settings')}>去维护期初余额</button>
                        </EmptyGuide>
                      </td>
                    </tr>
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
