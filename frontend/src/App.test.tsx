import { render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { formatCents } from './lib/money'

describe('formatCents', () => {
  it('formats integer cents without floating-point yuan conversion', () => {
    expect(formatCents(338_998_050)).toBe('¥3,389,980.50')
    expect(formatCents(5)).toBe('¥0.05')
    expect(formatCents(-12_345)).toBe('-¥123.45')
    expect(formatCents(0)).toBe('¥0.00')
  })

  it('rejects non-integer cents', () => {
    expect(() => formatCents(1.5)).toThrow(RangeError)
  })
})

describe('App scaffold', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('renders the Chinese ledger shell and the balanced proof', () => {
    vi.stubGlobal('fetch', vi.fn(() => new Promise(() => {})))
    render(<App />)

    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('让每一笔账，都有据可查。')
    expect(screen.getByRole('heading', { name: '试算平衡' })).toBeInTheDocument()
    expect(screen.getByRole('table', { name: /试算平衡示例/ })).toBeInTheDocument()
    expect(screen.getByText('借贷差额')).toBeInTheDocument()
    expect(screen.getByText('第零阶段 · 契约冻结')).toBeInTheDocument()
    expect(screen.getByText('第一阶段')).toBeInTheDocument()
    expect(screen.getByText('第四阶段')).toBeInTheDocument()
    expect(screen.queryByText(/Phase|Win11|\bexe\b/)).not.toBeInTheDocument()
    expect(screen.queryByLabelText(/Phase/)).not.toBeInTheDocument()
    expect(screen.getByText('已验收')).toBeInTheDocument()
  })

  it('shows a connected status when the health endpoint answers', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({
        ok: true,
        json: async () => ({
          status: 'ok',
          service: 'local-accounting',
          api_version: '1.1.0',
          schema_version: '2',
        }),
      })),
    )
    render(<App />)

    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('本机服务已连接'))
  })

  it('shows an offline status when the health endpoint is unavailable', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => Promise.reject(new Error('offline'))))
    render(<App />)

    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('本机服务尚未启动'))
  })
})
