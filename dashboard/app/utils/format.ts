// Час у JSON — «настінний» AEST у мс, записаний як UTC. Тому лише UTC-геттери.
export const pad = (n: number) => String(n).padStart(2, '0')

export function hhmm(ms: number): string {
  const d = new Date(ms)
  return `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`
}

export function dayLabel(ms: number): string {
  const d = new Date(ms)
  return `${pad(d.getUTCDate())}.${pad(d.getUTCMonth() + 1)}`
}

export function isoDay(ms: number): string {
  return new Date(ms).toISOString().slice(0, 10)
}

export function fmt(x: number | null | undefined, digits = 1): string {
  if (x === null || x === undefined || Number.isNaN(x)) return '—'
  return x.toLocaleString('uk-UA', { minimumFractionDigits: digits, maximumFractionDigits: digits })
}

export function signed(x: number | null | undefined, digits = 1): string {
  if (x === null || x === undefined) return '—'
  return (x > 0 ? '+' : x < 0 ? '−' : '') + fmt(Math.abs(x), digits)
}

const UA_MONTHS = ['січ', 'лют', 'бер', 'кві', 'тра', 'чер', 'лип', 'сер', 'вер', 'жов', 'лис', 'гру']
export function monthLabel(ym: string): string {
  const [y, m] = ym.split('-')
  return `${UA_MONTHS[Number(m) - 1]} ${y.slice(2)}`
}

export function esc(s: string): string {
  return s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]!)
}
