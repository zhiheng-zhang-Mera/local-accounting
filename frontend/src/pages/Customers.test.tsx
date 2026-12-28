import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import Customers from './Customers'

afterEach(() => vi.unstubAllGlobals())

it('filters trade history and saves edits through the existing trade endpoint', async () => {
  const totals = {
    debt_status: 'WE_OWE', has_debt: true, continuous_total_cents: 1000,
    receivable_cents: 0, payable_cents: 1000,
  }
  const company = { id: 2, code: 'A01', name: '甲公司', lifetime_totals: totals }
  let trade = {
    id: 3, trade_date: '2025-12-31', trade_type: 'BUY', product_name: '测试商品', unit: '件',
    quantity: 2, unit_price_cents: 500, total_amount_cents: 1000, freight_cents: 0,
    cost_cents: 0, profit_cents: 0, note: '历史采购',
  }
  const fetchMock = vi.fn(async (input: string, init?: RequestInit) => {
    const url = new URL(input, 'http://127.0.0.1')
    const path = url.pathname
    if (path.endsWith('/trades/3') && init?.method === 'PATCH') {
      const changes = JSON.parse(String(init.body))
      trade = { ...trade, ...changes, total_amount_cents: changes.quantity * changes.unit_price_cents }
      return Response.json(trade)
    }
    if (path.endsWith('/customer-companies')) return Response.json({ items: [company], total: 1 })
    if (path.endsWith('/summary')) return Response.json({ company, as_of_period: '2026-01', lifetime_totals: totals })
    if (path.endsWith('/cash-flows')) return Response.json({ items: [] })
    if (path.endsWith('/inventory')) return Response.json({ items: [{
      product_name: trade.product_name, unit: trade.unit, opening_quantity: 0,
      bought_quantity: trade.quantity, sold_quantity: 0, stock_quantity: trade.quantity,
    }] })
    if (path.endsWith('/customer-debt-overview')) return Response.json({
      receivable_cents: 0, payable_cents: trade.total_amount_cents, received_excess_cents: 0, paid_excess_cents: 0,
    })
    if (path.endsWith('/trades')) return Response.json({ items: [trade], total: 1 })
    return Response.json({}, { status: 404 })
  })
  vi.stubGlobal('fetch', fetchMock)
  render(<Customers ledgerId="test-ledger" period="2026-01" />)

  await screen.findByText('2025-12-31')
  fireEvent.change(screen.getByLabelText('关键词'), { target: { value: '历史' } })
  fireEvent.change(screen.getByLabelText('交易类型'), { target: { value: 'BUY' } })
  fireEvent.click(screen.getByRole('button', { name: '查询', exact: true }))
  await waitFor(() => {
    expect(fetchMock.mock.calls.some(([path]) => {
      const params = new URL(path, 'http://127.0.0.1').searchParams
      return params.get('q') === '历史' && params.get('trade_type') === 'BUY'
    })).toBe(true)
  })

  fireEvent.click(await screen.findByRole('button', { name: '编辑', exact: true }))
  expect(screen.getByLabelText('数量 *')).toHaveValue(2)
  fireEvent.change(screen.getByLabelText('数量 *'), { target: { value: '5' } })
  fireEvent.click(screen.getByRole('button', { name: '保存交易' }))
  await screen.findByText('交易已更新，库存和欠款余额已重新计算。')
  expect(trade.quantity).toBe(5)
  expect(trade.unit).toBe('件')
  fireEvent.click(screen.getByRole('button', { name: '查看库存' }))
  const stockRow = await screen.findByRole('row', { name: '测试商品 件 0 5 0 5 编辑期初' })
  expect(within(stockRow).getAllByRole('cell', { name: '5' })).toHaveLength(2)
})
