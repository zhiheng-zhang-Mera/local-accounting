import { useEffect, useState } from 'react'
import SuggestionInput from './components/SuggestionInput'
import { api, errorMessage, type AnyRecord } from './api'
import Closing from './pages/Closing'
import Bank from './pages/Bank'
import Customers from './pages/Customers'
import Dashboard from './pages/Dashboard'
import Operations from './pages/Operations'
import Reports from './pages/Reports'
import Settings from './pages/Settings'
import Vouchers from './pages/Vouchers'
import Books from './pages/Books'
import { startBrowserSession } from './session'

type PageKey = 'dashboard' | 'vouchers' | 'books' | 'reports' | 'closing' | 'customers' | 'bank' | 'settings' | 'operations'
type LedgerForm = { name: string; company_name: string }

const NAV: { key: PageKey; label: string; icon: string; hint: string }[] = [
  { key: 'dashboard', label: '工作台', icon: '台', hint: '总览' },
  { key: 'vouchers', label: '凭证管理', icon: '凭', hint: '填制与审核' },
  { key: 'books', label: '账簿查询', icon: '账', hint: '余额表与明细' },
  { key: 'reports', label: '财务报表', icon: '表', hint: '三大报表' },
  { key: 'closing', label: '期末处理', icon: '结', hint: '结转与结账' },
  { key: 'customers', label: '客户经营台账', icon: '客', hint: '买卖与往来' },
  { key: 'bank', label: '出纳流水', icon: '银', hint: '银行导入与草稿' },
  { key: 'settings', label: '基础资料', icon: '设', hint: '期初与科目' },
  { key: 'operations', label: '数据安全', icon: '安', hint: '备份与自检' },
]

function defaultPeriod(): string {
  const today = new Date()
  return `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}`
}

export default function App() {
  const [booted, setBooted] = useState(false)
  const [ledgers, setLedgers] = useState<AnyRecord[]>([])
  const [ledgerId, setLedgerId] = useState('')
  const [page, setPage] = useState<PageKey>('dashboard')
  const [period, setPeriod] = useState(defaultPeriod)
  const [error, setError] = useState('')
  const [showLedgerModal, setShowLedgerModal] = useState(false)
  const [ledgerForm, setLedgerForm] = useState<LedgerForm>({ name: '', company_name: '' })
  const [creating, setCreating] = useState(false)
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [message, setMessage] = useState('')
  const [copying, setCopying] = useState(false)
  const [showRenameModal, setShowRenameModal] = useState(false)
  const [renameForm, setRenameForm] = useState({ name: '', company_name: '' })
  const [renaming, setRenaming] = useState(false)

  useEffect(() => startBrowserSession(), [])

  const applyLedgers = (list: AnyRecord[], preferred?: string) => {
    setLedgers(list)
    if (list.length === 0) {
      setLedgerId('')
      try { window.localStorage.removeItem('hengzhang.ledger') } catch { /* ignore */ }
      return
    }
    const stored = preferred ?? ledgerId
    const next = list.find((item) => item.id === stored)?.id ?? list[0].id
    setLedgerId(next)
    try { window.localStorage.setItem('hengzhang.ledger', next) } catch { /* ignore */ }
  }

  const loadLedgers = async (preferred?: string) => {
    const list = await api<AnyRecord[]>('/ledgers')
    applyLedgers(list, preferred)
  }

  useEffect(() => {
    let active = true
    let stored = ''
    try { stored = window.localStorage.getItem('hengzhang.ledger') ?? '' } catch { /* ignore */ }
    api<AnyRecord[]>('/ledgers')
      .then((list) => {
        if (!active) return
        applyLedgers(list, stored)
      })
      .catch((err) => {
        if (active) setError(errorMessage(err))
      })
      .finally(() => {
        if (active) setBooted(true)
      })
    return () => { active = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    try {
      if (ledgerId) window.localStorage.setItem('hengzhang.ledger', ledgerId)
    } catch { /* ignore */ }
  }, [ledgerId])

  useEffect(() => {
    if (!ledgerId) return
    let active = true
    api<AnyRecord[]>(`/ledgers/${ledgerId}/periods`)
      .then((periods) => {
        if (!active) return
        if (periods.length > 0 && !periods.some((item) => item.period === period)) {
          setPeriod(periods[periods.length - 1].period)
        }
      })
      .catch(() => { /* period list is optional for first use */ })
    return () => { active = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ledgerId])

  useEffect(() => {
    try { window.localStorage.setItem('hengzhang.period', period) } catch { /* ignore */ }
  }, [period])

  const createLedger = async () => {
    setError('')
    if (!ledgerForm.name.trim()) {
      setError('请填写账套名称')
      return
    }
    setCreating(true)
    try {
      const created = await api<AnyRecord>('/ledgers', {
        method: 'POST',
        body: JSON.stringify({ name: ledgerForm.name.trim(), company_name: ledgerForm.company_name.trim() || ledgerForm.name.trim() }),
      })
      const fallbackPeriod = defaultPeriod()
      setShowLedgerModal(false)
      setLedgerForm({ name: '', company_name: '' })
      setPeriod(fallbackPeriod)
      setPage('dashboard')
      await loadLedgers(created.id)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setCreating(false)
    }
  }

  const copyLedger = async () => {
    if (!ledgerId || copying) return
    setCopying(true)
    setError('')
    setMessage('')
    try {
      const copied = await api<AnyRecord>(`/ledgers/${ledgerId}/copy`, { method: 'POST' })
      setPeriod(defaultPeriod())
      setPage('dashboard')
      await loadLedgers(copied.id)
      setLedgerId(copied.id)
      setMessage(`已复制账套“${copied.name}”，副本数据与原账套完全一致，并已自动切换到副本。`)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setCopying(false)
    }
  }

  const openRenameModal = () => {
    if (!currentLedger) return
    setError('')
    setMessage('')
    setRenameForm({ name: String(currentLedger.name ?? ''), company_name: String(currentLedger.company_name ?? '') })
    setShowRenameModal(true)
  }

  const renameLedger = async () => {
    if (!ledgerId || renaming) return
    const name = renameForm.name.trim()
    if (!name) {
      setError('账套名称不能为空')
      return
    }
    setRenaming(true)
    setError('')
    try {
      const updated = await api<AnyRecord>(`/ledgers/${ledgerId}`, {
        method: 'PATCH',
        body: JSON.stringify({ name, company_name: renameForm.company_name.trim() || name }),
      })
      await loadLedgers(ledgerId)
      setShowRenameModal(false)
      setMessage(`账套名称已修改为“${updated.name}”，修改已保存。`)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setRenaming(false)
    }
  }

  const currentLedger = ledgers.find((item) => item.id === ledgerId)
  const currentNav = NAV.find((item) => item.key === page) ?? NAV[0]

  if (!booted) {
    return <div className="boot-screen"><div className="boot-mark">衡</div><h1>衡账云会计</h1><p>正在启动本机账套……</p></div>
  }

  if (!ledgerId) {
    return (
      <div className="onboarding">
        <div className="onboarding-left">
          <div className="brand-large"><span className="brand-seal">衡</span><div><b>衡账</b><small>本地小微企业云会计</small></div></div>
          <span className="eyebrow">本地优先 · 数据只在此电脑</span>
          <h1>把每一笔账，<br />记得明明白白。</h1>
          <p>多账套、凭证审核过账、三大财务报表、客户经营台账一体化。无需联网，不依赖云端，不包含报税功能。</p>
          <ul>
            <li>金额精确到分，凭证借贷强校验</li>
            <li>小企业会计准则预置科目与报表</li>
            <li>账套按 SQLite 单文件独立存储</li>
          </ul>
        </div>
        <div className="onboarding-card">
          <span className="eyebrow">开始使用</span>
          <h2>新建第一个账套</h2>
          <p>账套建立后自动带入小企业会计准则科目、客户经营台账与报表公式。</p>
          {error && <div className="alert alert-error">{error}</div>}
          <label><span>账套名称</span><SuggestionInput options={ledgers.map((ledger) => ledger.name ?? '')} value={ledgerForm.name} onValueChange={(value) => setLedgerForm({ ...ledgerForm, name: value })} placeholder="如：衡账演示账套" /></label>
          <label><span>企业名称</span><SuggestionInput options={ledgers.map((ledger) => ledger.company_name ?? '')} value={ledgerForm.company_name} onValueChange={(value) => setLedgerForm({ ...ledgerForm, company_name: value })} placeholder="如：宁波衡账贸易有限公司" /></label>
          <button className="btn btn-primary wide" disabled={creating} onClick={createLedger}>{creating ? '正在建账……' : '创建账套并进入'}</button>
        </div>
      </div>
    )
  }

  return (
    <div className="app-shell">
      <aside className={`sidebar ${sidebarOpen ? 'open' : ''}`}>
        <div className="sidebar-brand">
          <span className="brand-seal">衡</span>
          <div><b>衡账云会计</b><small>本地版 · 精斗式工作台</small></div>
        </div>
        <div className="company-chip">
          <span>当前账套</span>
          <b>{currentLedger?.name ?? '我的账套'}</b>
          <small>{currentLedger?.company_name ?? ''}</small>
        </div>
        <nav className="side-nav" aria-label="主导航">
          {NAV.map((item) => (
            <button
              key={item.key}
              className={page === item.key ? 'active' : ''}
              onClick={() => { setPage(item.key); setSidebarOpen(false) }}
            >
              <span className="nav-icon">{item.icon}</span>
              <span className="nav-text"><b>{item.label}</b><small>{item.hint}</small></span>
            </button>
          ))}
        </nav>
        <div className="sidebar-foot">
          <span className="online-dot" />
          <div><b>本机运行</b><small>127.0.0.1 · 数据不离机</small></div>
        </div>
      </aside>

      <div className="main-shell">
        <header className="topbar">
          <div className="topbar-left">
            <button className="mobile-menu" onClick={() => setSidebarOpen(!sidebarOpen)} aria-label="展开导航">☰</button>
            <div><span className="breadcrumb">衡账 / {currentLedger?.name ?? '账套'}</span><h1>{currentNav.label}</h1></div>
          </div>
          <div className="topbar-right">
            <label className="topbar-field"><span>当前账套</span>
              <select value={ledgerId} onChange={(e) => { setLedgerId(e.target.value); setPage('dashboard') }}>
                {ledgers.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
              </select>
            </label>
            <label className="topbar-field"><span>会计期间</span>
              <input type="month" value={period} onChange={(e) => setPeriod(e.target.value)} />
            </label>
            <button className="btn small" disabled={copying || !currentLedger} onClick={copyLedger}>{copying ? '正在复制…' : '复制账套'}</button>
            <button className="btn small" disabled={!currentLedger} onClick={openRenameModal}>重命名</button>
            <button className="btn" onClick={() => setShowLedgerModal(true)}>＋ 新建账套</button>
            <div className="user-badge"><span>财</span><b>本地财务</b></div>
          </div>
        </header>

        <main className="main-content">
          {message && <div className="alert alert-success">{message}<button className="link-button" onClick={() => setMessage('')}>关闭</button></div>}
          {error && <div className="alert alert-error">{error}</div>}
          {page === 'dashboard' && (
            <Dashboard ledgerId={ledgerId} period={period} companyName={currentLedger?.company_name ?? ''} onNavigate={(next) => setPage(next as PageKey)} />
          )}
          {page === 'vouchers' && <Vouchers ledgerId={ledgerId} period={period} />}
          {page === 'books' && <Books ledgerId={ledgerId} period={period} onNavigate={(next) => setPage(next as PageKey)} />}
          {page === 'reports' && <Reports ledgerId={ledgerId} period={period} onNavigate={(next) => setPage(next as PageKey)} />}
          {page === 'closing' && <Closing ledgerId={ledgerId} period={period} onNavigate={(next) => setPage(next as PageKey)} />}
          {page === 'customers' && <Customers key={ledgerId} ledgerId={ledgerId} period={period} />}
          {page === 'bank' && <Bank ledgerId={ledgerId} period={period} onNavigate={(next) => setPage(next as PageKey)} />}
          {page === 'settings' && <Settings ledgerId={ledgerId} period={period} onLedgerChanged={() => { loadLedgers(ledgerId).catch((err) => setError(errorMessage(err))) }} />}
          {page === 'operations' && (
            <Operations
              ledgerId={ledgerId}
              period={period}
              onLedgerRestored={(restoredId) => {
                loadLedgers(restoredId).then(() => {
                  setLedgerId(restoredId)
                  setPage('dashboard')
                }).catch((err) => setError(errorMessage(err)))
              }}
            />
          )}
        </main>
      </div>

      {sidebarOpen && <div className="sidebar-overlay" onClick={() => setSidebarOpen(false)} />}

      {showLedgerModal && (
        <div className="modal-backdrop">
          <div className="modal small-modal">
            <div className="modal-header"><div><h2>新建账套</h2><p>每个账套使用独立的本地 SQLite 数据库，数据互不影响。</p></div><button className="icon-btn" onClick={() => setShowLedgerModal(false)}>×</button></div>
            {error && <div className="alert alert-error">{error}</div>}
            <div className="form-grid">
              <label><span>账套名称 *</span><SuggestionInput options={ledgers.map((ledger) => ledger.name ?? '')} value={ledgerForm.name} onValueChange={(value) => setLedgerForm({ ...ledgerForm, name: value })} placeholder="如：2026 年经营账" /></label>
              <label><span>企业名称</span><SuggestionInput options={ledgers.map((ledger) => ledger.company_name ?? '')} value={ledgerForm.company_name} onValueChange={(value) => setLedgerForm({ ...ledgerForm, company_name: value })} placeholder="如：宁波衡账贸易有限公司" /></label>
            </div>
            <div className="modal-actions"><button className="btn" onClick={() => setShowLedgerModal(false)}>取消</button><button className="btn btn-primary" disabled={creating} onClick={createLedger}>{creating ? '正在建账……' : '创建账套'}</button></div>
          </div>
        </div>
      )}

      {showRenameModal && currentLedger && (
        <div className="modal-backdrop">
          <div className="modal small-modal">
            <div className="modal-header"><div><h2>修改账套名称</h2><p>账套名称可随时自定义修改；企业名称也可一并调整，账套数据不受影响。</p></div><button className="icon-btn" onClick={() => setShowRenameModal(false)}>×</button></div>
            {error && <div className="alert alert-error">{error}</div>}
            <div className="form-grid">
              <label><span>账套名称 *</span><SuggestionInput options={ledgers.map((ledger) => ledger.name ?? '')} value={renameForm.name} onValueChange={(value) => setRenameForm({ ...renameForm, name: value })} placeholder="请输入新的账套名称" autoFocus /></label>
              <label><span>企业名称</span><SuggestionInput options={ledgers.map((ledger) => ledger.company_name ?? '')} value={renameForm.company_name} onValueChange={(value) => setRenameForm({ ...renameForm, company_name: value })} placeholder="请输入企业名称" /></label>
            </div>
            <div className="modal-actions"><button className="btn" onClick={() => setShowRenameModal(false)}>取消</button><button className="btn btn-primary" disabled={renaming} onClick={renameLedger}>{renaming ? '正在保存……' : '保存修改'}</button></div>
          </div>
        </div>
      )}
    </div>
  )
}
