import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { centsToYuanInput, formatCents, yuanInputToCents } from './lib/money'
import { errorMessage } from './api'

const LEDGER = {
  id: '11111111-1111-4111-8111-111111111111',
  name: '演示账套',
  company_name: '衡账测试小微企业',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}

function emptyReport() {
  return {
    report: 'balance_sheet',
    title: '资产负债表',
    form_code: '会小企01表',
    period: '2026-12',
    currency: 'CNY',
    unit: 'cent',
    primary_heading: '期末余额',
    secondary_heading: '年初余额',
    rows: [],
    checks: [],
    generated_at: '2026-12-22T00:00:00Z',
  }
}

describe('整数分金额工具', () => {
  it('精确格式化整数分，不经过浮点运算', () => {
    expect(formatCents(338_998_050)).toBe('¥3,389,980.50')
    expect(formatCents(5)).toBe('¥0.05')
    expect(formatCents(-12_345)).toBe('-¥123.45')
    expect(formatCents(0)).toBe('¥0.00')
  })

  it('在元字符串与整数分之间无损转换', () => {
    expect(yuanInputToCents('3,389,980.50')).toBe(338_998_050)
    expect(yuanInputToCents('0.05')).toBe(5)
    expect(yuanInputToCents('-123.45')).toBe(-12_345)
    expect(yuanInputToCents('')).toBe(0)
    expect(centsToYuanInput(338_998_050)).toBe('3389980.50')
    expect(() => yuanInputToCents('1.234')).toThrow('最多两位小数')
  })

  it('把浏览器 Failed to fetch 替换为可操作的中文提示', () => {
    expect(errorMessage(new TypeError('Failed to fetch'))).toBe(
      '暂时无法连接本机记账服务。请确认衡账程序仍在运行、没有关闭最后的页面，然后刷新页面重试。',
    )
    expect(errorMessage(new Error('Failed to fetch'))).toContain('暂时无法连接本机记账服务')
    expect(errorMessage(new Error('借贷不平衡'))).toBe('借贷不平衡')
  })
})

describe('衡账工作台', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    window.localStorage.clear()
  })

  it('没有账套时显示中文新建账套引导', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({ ok: true, status: 200, json: async () => [] })),
    )
    render(<App />)
    expect(await screen.findByRole('heading', { name: '新建第一个账套' })).toBeInTheDocument()
    expect(screen.getByText('本地优先 · 数据只在此电脑')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '创建账套并进入' })).toBeInTheDocument()
  })

  it('存在账套时显示精斗式中文会计工作台与导航', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        let data: unknown = {}
        if (url.endsWith('/api/v1/ledgers')) data = [LEDGER]
        else if (url.includes('/periods')) data = []
        else if (url.includes('/reports/')) data = emptyReport()
        else if (url.includes('/customer-companies')) data = { items: [] }
        return { ok: true, status: 200, json: async () => data }
      }),
    )
    render(<App />)
    expect(await screen.findByRole('heading', { level: 1, name: '工作台' })).toBeInTheDocument()
    expect(screen.getByText('衡账云会计')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /凭证管理/ })).toBeInTheDocument()
    expect(await screen.findByRole('button', { name: '新增凭证' })).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: '当前账套' })).toBeInTheDocument()
    expect(screen.queryByText(/Phase|Win11/)).not.toBeInTheDocument()
  })

  it('账簿和财务报表为空时显示“目前为空”并引导用户创建信息', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        let data: unknown = {}
        if (url.endsWith('/api/v1/ledgers')) data = [LEDGER]
        else if (url.includes('/periods')) data = []
        else if (url.includes('/reports/')) data = emptyReport()
        else if (url.includes('/customer-companies')) data = { items: [] }
        else if (url.includes('/accounts?active_only=true')) {
          data = [{ code: '1001', name: '库存现金', is_leaf: true, is_active: true }]
        } else if (url.includes('/books/account-balances')) {
          data = { items: [], total: 0, page: 1, page_size: 500 }
        }
        return { ok: true, status: 200, json: async () => data }
      }),
    )
    render(<App />)
    await screen.findByRole('heading', { level: 1, name: '工作台' })
    await screen.findByRole('button', { name: /账簿查询/ })
    fireEvent.click(screen.getByRole('button', { name: /账簿查询/ }))
    expect(await screen.findByRole('button', { name: '去录入期初余额' })).toBeInTheDocument()
    expect(screen.getByText('目前为空')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '去新增凭证' })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /财务报表/ }))
    expect(await screen.findByRole('button', { name: '去录入期初余额' })).toBeInTheDocument()
    expect(screen.getByText('目前为空')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: '去新增凭证' }).length).toBeGreaterThan(0)
  })
})
