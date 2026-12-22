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
