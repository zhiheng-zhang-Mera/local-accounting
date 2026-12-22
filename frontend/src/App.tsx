import { useEffect, useState } from 'react'
import { formatCents } from './lib/money'

type ServiceState = 'checking' | 'ready' | 'offline'

type ProofLine = {
  code: string
  name: string
  debitCents: number
  creditCents: number
}

const PROOF_LINES: ProofLine[] = [
  { code: '1001', name: '库存现金', debitCents: 12_840_000, creditCents: 0 },
  { code: '1002', name: '银行存款', debitCents: 326_158_050, creditCents: 0 },
  { code: '3001', name: '实收资本', debitCents: 0, creditCents: 300_000_000 },
  { code: '5001', name: '主营业务收入', debitCents: 0, creditCents: 38_998_050 },
]

const TOTAL_DEBIT_CENTS = PROOF_LINES.reduce((sum, line) => sum + line.debitCents, 0)
const TOTAL_CREDIT_CENTS = PROOF_LINES.reduce((sum, line) => sum + line.creditCents, 0)

const STAGES = [
  { phase: 'Phase 0', title: '契约与种子', note: '已完成 · 建表、接口与准则数据冻结', state: 'done' },
  { phase: 'Phase 1', title: '凭证、账簿与客户台账', note: '待施工 · 最小记账闭环与精斗云式工作台', state: 'next' },
  { phase: 'Phase 2', title: '期末与报表', note: '待施工 · 结转、锁期、三大报表', state: 'later' },
  { phase: 'Phase 3', title: '出纳与运维', note: '待施工 · 流水导入、备份、自检', state: 'later' },
  { phase: 'Phase 4', title: '单文件交付', note: '待施工 · Go 后端与 Win11 单 exe', state: 'later' },
] as const

function useServiceState(): ServiceState {
  const [state, setState] = useState<ServiceState>('checking')

  useEffect(() => {
    const controller = new AbortController()
    let active = true

    fetch('/api/v1/health', { signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) {
          throw new Error(`health status ${response.status}`)
        }
        const payload: unknown = await response.json()
        const ready =
          typeof payload === 'object' &&
          payload !== null &&
          'status' in payload &&
          payload.status === 'ok' &&
          'service' in payload &&
          payload.service === 'local-accounting'
        if (active) {
          setState(ready ? 'ready' : 'offline')
        }
      })
      .catch(() => {
        if (active) {
          setState('offline')
        }
      })

    return () => {
      active = false
      controller.abort()
    }
  }, [])

  return state
}

function ServiceBadge({ state }: { state: ServiceState }) {
  const labels: Record<ServiceState, string> = {
    checking: '正在检查本机服务',
    ready: '本机服务已连接',
    offline: '本机服务尚未启动',
  }
  return (
    <p className={`service-badge service-badge--${state}`} role="status" aria-live="polite">
      <span className="service-dot" aria-hidden="true" />
      {labels[state]}
    </p>
  )
}

function App() {
  const serviceState = useServiceState()
  const differenceCents = TOTAL_DEBIT_CENTS - TOTAL_CREDIT_CENTS

  return (
    <div className="page-frame">
      <a className="skip-link" href="#main-content">
        跳到主要内容
      </a>

      <div className="ledger-shell">
        <aside className="binding" aria-hidden="true">
          <span className="binding-title">本地账册</span>
          <span className="binding-rule" />
          <span className="binding-year">二〇二六</span>
        </aside>

        <div className="sheet">
          <header className="masthead">
            <a className="brand" href="#top" aria-label="衡账首页">
              <span className="brand-seal" aria-hidden="true">
                衡
              </span>
              <span className="brand-copy">
                <strong>衡账</strong>
                <span>本地小微记账</span>
              </span>
            </a>

            <nav className="top-nav" aria-label="页面导航">
              <a href="#proof">试算示例</a>
              <a href="#foundation">施工底稿</a>
              <span className="phase-chip">阶段 0 / 契约冻结</span>
            </nav>
          </header>

          <main id="main-content">
            <section className="hero" id="top" aria-labelledby="hero-title">
              <div className="hero-copy">
                <p className="kicker">一套只存在这台电脑上的账</p>
                <h1 id="hero-title">
                  让每一笔账，
                  <br />
                  都有据可查。
                </h1>
                <p className="lede">
                  为小微企业准备的本地复式记账工具。从凭证到账簿，再到三大报表，每一步都沿着同一套规则，
                  把「账账相符」做成可以验证的事实。
                </p>
                <ul className="principles" aria-label="产品原则">
                  <li>数据只存本机</li>
                  <li>金额精确到分</li>
                  <li>账簿由凭证重算</li>
                </ul>
              </div>

              <div className="proof-block" id="proof">
                <div className="proof-heading">
                  <div>
                    <p className="proof-eyebrow">会小企 · 记账样张</p>
                    <h2>试算平衡</h2>
                  </div>
                  <span className="balance-stamp" aria-label="借贷平衡">
                    平
                  </span>
                </div>

                <div className="table-scroll" tabIndex={0} aria-label="试算平衡示例表，可横向滚动">
                  <table className="proof-table">
                    <caption>试算平衡示例，非真实账套数据</caption>
                    <thead>
                      <tr>
                        <th scope="col">科目</th>
                        <th scope="col" className="number-cell">
                          借方
                        </th>
                        <th scope="col" className="number-cell">
                          贷方
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {PROOF_LINES.map((line) => (
                        <tr key={line.code}>
                          <th scope="row">
                            <span className="account-code">{line.code}</span>
                            <span>{line.name}</span>
                          </th>
                          <td className="number-cell">
                            {line.debitCents ? formatCents(line.debitCents) : '—'}
                          </td>
                          <td className="number-cell">
                            {line.creditCents ? formatCents(line.creditCents) : '—'}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                    <tfoot>
                      <tr>
                        <th scope="row">合计</th>
                        <td className="number-cell">{formatCents(TOTAL_DEBIT_CENTS)}</td>
                        <td className="number-cell">{formatCents(TOTAL_CREDIT_CENTS)}</td>
                      </tr>
                    </tfoot>
                  </table>
                </div>

                <div className="proof-foot">
                  <span>借贷差额</span>
                  <strong>{formatCents(differenceCents)}</strong>
                  <span className="proof-note">每一分都对得上，才允许进入下一步。</span>
                </div>
              </div>
            </section>

            <dl className="figures" aria-label="Phase 0 已冻结的数据">
              <div>
                <dt>准则一级科目</dt>
                <dd>66</dd>
                <span>资产、负债、权益、成本、损益</span>
              </div>
              <div>
                <dt>预置科目树</dt>
                <dd>250</dd>
                <span>含 212 个可记账末级科目</span>
              </div>
              <div>
                <dt>现金流分类项目</dt>
                <dd>16</dd>
                <span>经营、投资、筹资三类</span>
              </div>
              <div>
                <dt>标准报表行次</dt>
                <dd>107</dd>
                <span>资产负债表、利润表、现金流量表</span>
              </div>
            </dl>

            <section className="foundation" id="foundation" aria-labelledby="foundation-title">
              <div className="foundation-copy">
                <p className="kicker kicker--ink">当前施工底稿</p>
                <h2 id="foundation-title">
                  先把地基，
                  <br />
                  刻进合同里。
                </h2>
                <p>
                  Phase 0 不做业务界面，先把数据表、接口和《小企业会计准则》的取数规则固定下来。
                  下一步的凭证、账簿和报表，都必须从这份契约里长出来。
                </p>
                <div className="status-row">
                  <ServiceBadge state={serviceState} />
                  <span className="build-label">界面脚手架 · 等待 Phase 1 业务功能</span>
                </div>
              </div>

              <ol className="stage-list" aria-label="项目阶段">
                {STAGES.map((stage) => (
                  <li key={stage.phase} className={`stage-item stage-item--${stage.state}`}>
                    <span className="stage-phase">{stage.phase}</span>
                    <span className="stage-body">
                      <strong>{stage.title}</strong>
                      <span>{stage.note}</span>
                    </span>
                    <span className="stage-mark" aria-hidden="true">
                      {stage.state === 'done' ? '已验收' : stage.state === 'next' ? '下一步' : '未开始'}
                    </span>
                  </li>
                ))}
              </ol>
            </section>
          </main>

          <footer className="colophon">
            <span>衡账 · 本地版小微企业复式记账软件</span>
            <span>只监听 127.0.0.1 · 金额单位：整数分</span>
          </footer>
        </div>
      </div>
    </div>
  )
}

export default App
