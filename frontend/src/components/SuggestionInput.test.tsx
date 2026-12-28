import { fireEvent, render, screen, within } from '@testing-library/react'
import { useState } from 'react'
import { expect, it } from 'vitest'
import SuggestionInput from './SuggestionInput'

function Fields() {
  const [company, setCompany] = useState('')
  const [product, setProduct] = useState('')
  return (
    <>
      <label>公司名称<SuggestionInput value={company} onValueChange={setCompany} options={['宁波衡账公司', '宁波衡账公司']} /></label>
      <label>产品名称<SuggestionInput value={product} onValueChange={setProduct} options={['宁波衡账软件']} /></label>
    </>
  )
}

it('shows only matching values for the edited field and supports keyboard and pointer selection', () => {
  render(<Fields />)
  const company = screen.getByRole('combobox', { name: '公司名称' })
  const product = screen.getByRole('combobox', { name: '产品名称' })
  fireEvent.focus(company)
  expect(screen.queryByRole('listbox')).not.toBeInTheDocument()

  fireEvent.change(company, { target: { value: '衡账' } })
  const options = within(screen.getByRole('listbox')).getAllByRole('option')
  expect(options).toHaveLength(1)
  expect(options[0]).toHaveTextContent('宁波衡账公司')
  fireEvent.keyDown(company, { key: 'ArrowDown' })
  fireEvent.keyDown(company, { key: 'Enter' })
  expect(company).toHaveValue('宁波衡账公司')
  expect(screen.queryByRole('listbox')).not.toBeInTheDocument()

  fireEvent.change(product, { target: { value: '宁波' } })
  fireEvent.keyDown(product, { key: 'Escape' })
  expect(screen.queryByRole('listbox')).not.toBeInTheDocument()
  fireEvent.change(product, { target: { value: '衡账' } })
  fireEvent.click(screen.getByRole('option', { name: '宁波衡账软件' }))
  expect(product).toHaveValue('宁波衡账软件')
  expect(screen.queryByRole('listbox')).not.toBeInTheDocument()

  fireEvent.change(product, { target: { value: '全新产品' } })
  expect(product).toHaveValue('全新产品')
  expect(screen.queryByRole('listbox')).not.toBeInTheDocument()
})
