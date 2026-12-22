/**
 * Format integer CNY cents without ever converting them to a floating-point yuan amount.
 * This helper is for display only; all arithmetic stays in integer cents.
 */
export function formatCents(cents: number): string {
  if (!Number.isSafeInteger(cents)) {
    throw new RangeError('金额必须为安全范围内的整数分')
  }
  const sign = cents < 0 ? '-' : ''
  const absolute = Math.abs(cents)
  const yuan = Math.floor(absolute / 100)
    .toString()
    .replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  const fen = String(absolute % 100).padStart(2, '0')
  return `${sign}¥${yuan}.${fen}`
}

/** Parse a yuan text input into integer cents using string parts only (no float arithmetic). */
export function yuanInputToCents(input: string): number {
  const text = input.trim().replace(/,/g, '')
  if (!text) return 0
  const match = /^(-?)(\d+)(?:\.(\d{1,2}))?$/.exec(text)
  if (!match) {
    throw new Error('请输入正确的金额（最多两位小数）')
  }
  const sign = match[1] === '-' ? -1 : 1
  const yuan = Number(match[2])
  const fen = Number((match[3] ?? '').padEnd(2, '0'))
  const cents = sign * (yuan * 100 + fen)
  if (!Number.isSafeInteger(cents)) {
    throw new Error('金额超出可处理范围')
  }
  return cents
}

/** Convert integer cents to an editable yuan string without floating-point division. */
export function centsToYuanInput(cents: number): string {
  if (!Number.isSafeInteger(cents)) return '0.00'
  const sign = cents < 0 ? '-' : ''
  const absolute = Math.abs(cents)
  return `${sign}${Math.floor(absolute / 100)}.${String(absolute % 100).padStart(2, '0')}`
}
