// Спільна «анатомія» графіків: тонкі лінії 2px, волосяна сітка, ось часу в AEST (useUTC).
import type { Tokens } from '~/composables/useTheme'
import { esc, fmt, pad } from './format'

export const FONT = 'system-ui, -apple-system, "Segoe UI", sans-serif'

export function base(t: Tokens) {
  return {
    useUTC: true, // мітки часу вже зсунуті в «настінний» AEST
    animation: false,
    backgroundColor: 'transparent',
    textStyle: { fontFamily: FONT, color: t.text2 },
    grid: { left: 8, right: 16, top: 60, bottom: 8, containLabel: true },
    legend: {
      top: 0, left: 0, icon: 'roundRect', itemWidth: 14, itemHeight: 3, itemGap: 16,
      textStyle: { color: t.text2, fontSize: 12 },
    },
    tooltip: {
      backgroundColor: t.surface,
      borderColor: t.axis,
      borderWidth: 1,
      padding: [8, 10],
      textStyle: { color: t.text, fontSize: 12, fontFamily: FONT },
      extraCssText: 'border-radius:8px;box-shadow:0 2px 10px rgba(0,0,0,.15);',
    },
  }
}

export function timeAxis(t: Tokens, extra: object = {}) {
  return {
    type: 'time',
    axisLine: { lineStyle: { color: t.axis } },
    axisTick: { show: false },
    axisLabel: { color: t.text2, hideOverlap: true, formatter: timeLabel },
    splitLine: { show: false },
    axisPointer: { lineStyle: { color: t.axis, width: 1 } },
    ...extra,
  }
}

/** Північ → «05.12», інакше «06:00»; для довгих діапазонів — місяць/рік. */
function timeLabel(v: number, _i: number, ext?: { level?: number }) {
  const d = new Date(v)
  const h = d.getUTCHours()
  const m = d.getUTCMinutes()
  if (h === 0 && m === 0) {
    if (d.getUTCDate() === 1 && d.getUTCMonth() === 0) return `${d.getUTCFullYear()}`
    if (d.getUTCDate() === 1) return ['січ', 'лют', 'бер', 'кві', 'тра', 'чер', 'лип', 'сер', 'вер', 'жов', 'лис', 'гру'][d.getUTCMonth()]
    return `${pad(d.getUTCDate())}.${pad(d.getUTCMonth() + 1)}`
  }
  return `${pad(h)}:${pad(m)}`
}

/** Для графіків з однією серією: легенди немає, назву несе заголовок картки. */
export function single(t: Tokens) {
  return { legend: { show: false }, grid: { left: 8, right: 16, top: 32, bottom: 8, containLabel: true } }
}

export function categoryAxis(t: Tokens, data: string[], extra: object = {}) {
  return {
    type: 'category', data,
    axisLine: { lineStyle: { color: t.axis } },
    axisTick: { show: false },
    axisLabel: { color: t.text2, hideOverlap: true },
    axisPointer: { lineStyle: { color: t.axis, width: 1 } },
    ...extra,
  }
}

export function valueAxis(t: Tokens, name: string, extra: object = {}) {
  return {
    type: 'value', name,
    nameTextStyle: { color: t.text2, align: 'left', padding: [0, 0, 0, -8] },
    axisLabel: { color: t.text2 },
    axisLine: { show: false },
    splitLine: { lineStyle: { color: t.grid, width: 1, type: 'solid' } },
    ...extra,
  }
}

export function line(name: string, data: unknown[], color: string, extra: object = {}) {
  return {
    type: 'line', name, data, color,
    showSymbol: false, symbol: 'circle', symbolSize: 8,
    lineStyle: { width: 2, color, cap: 'round', join: 'round' },
    itemStyle: { color, borderColor: 'transparent' },
    emphasis: { disabled: true },
    ...extra,
  }
}

/** Ключ легенди для пунктирної лінії: два штрихи, щоб не плутати із суцільною того ж кольору. */
export const dashed = (name: string) => ({ name, icon: 'path://M0,0h6v3h-6z M8,0h6v3h-6z' })

/** Смуга між нижньою й верхньою межею: точки [x, низ, верх]; розриви — там, де є null. */
export function range(name: string, data: [number, number | null, number | null][], color: string) {
  const runs: [number, number, number][][] = [[]]
  for (const [x, lo, hi] of data) {
    if (lo === null || hi === null) runs.push([])
    else runs[runs.length - 1]!.push([x, lo, hi])
  }
  return {
    type: 'custom', name, data, color, silent: true, z: 1, clip: true,
    encode: { x: 0, y: [1, 2] },
    itemStyle: { color, opacity: 0.45 }, // ключ легенди; сама смуга прозоріша
    // увесь контур малює перша точка: окремі шматки дали б видимі шви
    renderItem: (params: any, api: any) => params.dataIndexInside !== 0 ? undefined : {
      type: 'group',
      children: runs.filter((r) => r.length > 1).map((r) => ({
        type: 'polygon', silent: true,
        shape: { points: [...r.map(([x, lo]) => api.coord([x, lo])), ...[...r].reverse().map(([x, , hi]) => api.coord([x, hi]))] },
        style: { fill: color, opacity: 0.27 },
      })),
    },
  }
}

/** Підказка на всю вертикаль: значення спереду (жирне), назва — другорядна, ключ — штрих. */
export function axisTooltip(t: Tokens, header: (axisValue: number | string) => string, unit = 'МВт', digits = 2) {
  return {
    trigger: 'axis',
    axisPointer: { type: 'line', lineStyle: { color: t.axis, width: 1 } },
    formatter: (params: any[]) => {
      if (!params.length) return ''
      const rows = params
        .filter((p) => p.value !== null && p.value !== undefined && (Array.isArray(p.value) ? p.value[1] !== null : true))
        .map((p) => {
          const v = Array.isArray(p.value) ? p.value[1] : p.value
          const text = p.seriesType === 'custom' ? `${fmt(v, digits)}–${fmt(p.value[2], digits)}` : fmt(v, digits)
          return `<div style="display:flex;align-items:center;gap:8px;line-height:20px">`
            + `<span style="display:inline-block;width:12px;height:2px;background:${p.color}"></span>`
            + `<b style="min-width:52px;font-variant-numeric:tabular-nums">${text} ${unit}</b>`
            + `<span style="color:${t.text2}">${esc(p.seriesName)}</span></div>`
        })
      return `<div style="color:${t.text2};margin-bottom:4px">${esc(header(params[0].axisValue))}</div>${rows.join('')}`
    },
  }
}
