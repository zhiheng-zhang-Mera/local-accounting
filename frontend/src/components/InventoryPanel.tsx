import { useState } from 'react'
import { api, errorMessage } from '../api'
import SuggestionInput from './SuggestionInput'

export type StockRow = {
  product_name: string
  unit: string
  opening_quantity: number
  bought_quantity: number
  sold_quantity: number
  stock_quantity: number
}

type Props = { ledgerId: string; rows: StockRow[]; onSaved: () => void }

export default function InventoryPanel({ ledgerId, rows, onSaved }: Props) {
  const [expanded, setExpanded] = useState(false)
  const [keyword, setKeyword] = useState('')
  const [opening, setOpening] = useState<{ name: string; unit: string; quantity: string; existing: boolean }>()
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const matches = rows.filter((row) => row.product_name.toLowerCase().includes(keyword.trim().toLowerCase()))

  async function saveOpening() {
    if (!opening || saving) return
    const quantity = Number(opening.quantity)
    if (!opening.name.trim() || !opening.quantity.trim() || !Number.isSafeInteger(quantity) || quantity < 0) {
      setError('请填写产品名称及非负整数期初数量')
      return
    }
    setSaving(true)
    setError('')
    try {
      await api(`/ledgers/${ledgerId}/inventory/opening`, {
        method: 'PUT',
        body: JSON.stringify({ product_name: opening.name, unit: opening.unit, quantity }),
      })
      setOpening(undefined)
      onSaved()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  return (
    <section className="panel">
      <div className="panel-header compact">
        <div><h3>商品库存台账</h3><p>按产品名称和单位归集，库存 = 期初 + 买入 − 卖出</p></div>
        <button className="btn" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>{expanded ? '收起库存' : '查看库存'}</button>
      </div>
      {expanded && (
        <>
          <div className="toolbar-row">
            <label className="inline-field"><span>查询商品</span><input value={keyword} onChange={(event) => setKeyword(event.target.value)} placeholder="产品名称" /></label>
            <button className="btn" onClick={() => {
              setError('')
              setOpening({ name: '', unit: '', quantity: '', existing: false })
            }}>登记期初库存</button>
          </div>
          <div className="table-wrap tall">
            <table className="data-table">
              <thead><tr><th>产品</th><th>单位</th><th className="num">期初</th><th className="num">累计入库</th><th className="num">累计出库</th><th className="num">当前库存</th><th /></tr></thead>
              <tbody>
                {matches.map((row) => (
                  <tr key={JSON.stringify([row.product_name, row.unit])}>
                    <td>{row.product_name}</td><td>{row.unit || '—'}</td>
                    <td className="num">{row.opening_quantity}</td><td className="num">{row.bought_quantity}</td><td className="num">{row.sold_quantity}</td>
                    <td className={row.stock_quantity < 0 ? 'num danger' : 'num'}>{row.stock_quantity}</td>
                    <td><button className="text-btn" onClick={() => {
                      setError('')
                      setOpening({ name: row.product_name, unit: row.unit, quantity: String(row.opening_quantity), existing: true })
                    }}>编辑期初</button></td>
                  </tr>
                ))}
                {matches.length === 0 && <tr><td colSpan={7} className="empty-cell">{keyword.trim() ? '没有匹配的商品' : '暂无库存记录，登记期初或录入买卖交易后显示。'}</td></tr>}
              </tbody>
            </table>
          </div>
        </>
      )}
      {opening && (
        <div className="modal-backdrop"><div className="modal small-modal">
          <div className="modal-header"><div><h2>{opening.existing ? '编辑期初库存' : '登记期初库存'}</h2><p>填写第一笔已录入买卖之前的库存数量。同名且同单位时，保存会替换原期初数量。</p></div></div>
          {error && <div role="alert" className="alert alert-error">{error}</div>}
          <div className="form-grid">
            <label><span>产品名称 *</span>{opening.existing ? <input readOnly value={opening.name} /> : (
              <SuggestionInput ledgerId={ledgerId} field="product_name" value={opening.name} onValueChange={(name) => setOpening({ ...opening, name })} />
            )}</label>
            <label><span>单位</span><input readOnly={opening.existing} value={opening.unit} onChange={(event) => setOpening({ ...opening, unit: event.target.value })} /></label>
            <label><span>期初数量 *</span><input type="number" min="0" step="1" value={opening.quantity} onChange={(event) => setOpening({ ...opening, quantity: event.target.value })} /></label>
          </div>
          <div className="modal-actions"><button className="btn" disabled={saving} onClick={() => setOpening(undefined)}>取消</button><button className="btn btn-primary" disabled={saving} onClick={saveOpening}>保存期初</button></div>
        </div></div>
      )}
    </section>
  )
}
