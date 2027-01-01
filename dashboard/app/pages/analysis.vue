<script setup lang="ts">
import type { Tokens } from '~/composables/useTheme'
import type { Metrics, Outages, Regimes } from '~/utils/types'

const { tokens, theme } = useTheme()
const { data: metrics } = useJson<Metrics>('metrics.json')
const { data: reg } = useJson<Regimes>('regimes.json')
const { data: out } = useJson<Outages>('outages.json')

// Послідовна шкала одного відтінку (синій): світла — «більше = темніше», темна — «більше = яскравіше»
const SEQ = {
  light: ['#e6f0fc', '#b6d5f8', '#6aabf1', '#2370cd', '#0e3d7e'],
  dark: ['#14263d', '#0f4a96', '#257de0', '#6aabf1', '#b6d5f8'],
}
// Розбіжна шкала: синій (недопрогноз) ↔ сірий нуль ↔ червоний (перепрогноз)
const DIV = {
  light: ['#1757ac', '#84b9f3', '#efefef', '#f59a9a', '#b72e2f'],
  dark: ['#519ced', '#1b4f8f', '#383838', '#8f2f30', '#eb6263'],
}

function heatOption(kind: 'nmae' | 'nmbe') {
  const t = tokens.value
  const H = metrics.value?.heatmap
  if (!H) return null
  const grid = kind === 'nmae' ? H.nmae : H.nmbe
  const data: [number, number, number | null][] = []
  grid.forEach((row, yi) => row.forEach((v, xi) => data.push([xi, yi, v])))
  const vals = data.map((d) => d[2]).filter((v): v is number => v !== null)
  const lim = kind === 'nmbe' ? Math.ceil(Math.max(...vals.map(Math.abs))) : Math.ceil(Math.max(...vals))
  return {
    ...base(t),
    legend: { show: false },
    grid: { left: 8, right: 16, top: 8, bottom: 56, containLabel: true },
    tooltip: {
      ...base(t).tooltip, trigger: 'item',
      formatter: (p: any) => `<b>${kind === 'nmbe' ? signed(p.value[2], 1) : fmt(p.value[2], 1)} %</b> `
        + `<span style="color:${t.text2}">${kind === 'nmae' ? 'nMAE' : 'зміщення'} · ${monthLabel(H.months[p.value[0]])}, година до ${String(H.hours[p.value[1]]).padStart(2, '0')}:00</span>`,
    },
    xAxis: categoryAxis(t, H.months.map(monthLabel), { splitArea: { show: false } }),
    yAxis: categoryAxis(t, H.hours.map((h) => `${String(h).padStart(2, '0')}:00`), { axisLine: { show: false } }),
    visualMap: {
      type: 'continuous', orient: 'horizontal', left: 'center', bottom: 0, itemHeight: 160, itemWidth: 10,
      min: kind === 'nmbe' ? -lim : 0, max: lim, calculable: false,
      text: kind === 'nmbe' ? [`+${lim} % перепрогноз`, `−${lim} % недопрогноз`] : [`${lim} %`, '0 %'],
      textStyle: { color: t.text2, fontSize: 11 },
      inRange: { color: (kind === 'nmbe' ? DIV : SEQ)[theme.value] },
    },
    series: [{
      type: 'heatmap', data,
      itemStyle: { borderColor: t.surface, borderWidth: 2, borderRadius: 2 },
      emphasis: { itemStyle: { borderColor: t.text, borderWidth: 1 } },
    }],
  }
}
const heatNmae = computed(() => heatOption('nmae'))
const heatBias = computed(() => heatOption('nmbe'))

// таблиця «модель × місяць» з тлом за послідовною шкалою
// шкала — за моделями NWP і ансамблем; базові прогнози (гірші) просто впираються в найтемніший крок
const monthRange = computed(() => {
  const rows = (metrics.value?.monthly.rows ?? []).filter((r) => !['persistence', 'climatology'].includes(r.model))
  const v = rows.flatMap((r) => r.nmae).filter((x): x is number => x !== null)
  return { min: Math.min(...v), max: Math.max(...v) }
})
function cellStyle(v: number | null, range = monthRange.value) {
  if (v === null) return {}
  const ramp = SEQ[theme.value]
  const { min, max } = range
  const k = Math.min(ramp.length - 1, Math.max(0, Math.round(((v - min) / (max - min || 1)) * (ramp.length - 1))))
  const darkText = theme.value === 'light' ? k <= 2 : k >= 3
  return { background: ramp[k], color: darkText ? '#191919' : '#ffffff' }
}

// статистична корекція ансамблю: ті самі години для всіх трьох варіантів
const cor = computed(() => metrics.value?.correction ?? null)
const corLgbm = computed(() => cor.value?.rows.find((r) => r.model === 'ens_lgbm') ?? null)
const corOption = computed(() => {
  const t = tokens.value
  const C = cor.value
  if (!C) return null
  const color: Record<string, string> = { ensemble: t.s1, ens_hourly: t.muted, ens_lgbm: t.s4 }
  return {
    ...base(t),
    legend: { ...base(t).legend, icon: 'roundRect', itemHeight: 10, itemWidth: 10 },
    tooltip: { ...base(t).tooltip, ...axisTooltip(t, (v) => String(v), '%'), axisPointer: { type: 'shadow', shadowStyle: { color: t.grid, opacity: 0.4 } } },
    xAxis: categoryAxis(t, C.monthly.months.map(monthLabel)),
    yAxis: valueAxis(t, 'nMAE, %', { min: 0 }),
    series: C.monthly.rows.map((r) => ({
      type: 'bar', name: r.label, data: r.nmae, barMaxWidth: 16, barGap: '15%',
      itemStyle: { color: color[r.model], borderRadius: [4, 4, 0, 0] },
    })),
  }
})

// смуга P10–P90: чи накриває факт і чи показує надійність
const bandQ = computed(() => metrics.value?.band ?? null)
const WIDTHS = { narrow: 'Вузька смуга', medium: 'Середня', wide: 'Широка смуга' }
function bandBars(names: string[], values: number[], digits: number, target?: number) {
  const t = tokens.value
  return {
    ...base(t), ...single(t),
    tooltip: { ...base(t).tooltip, trigger: 'item', formatter: (p: any) => `<b>${fmt(p.value, 1)} %</b> <span style="color:${t.text2}">${esc(p.name)}</span>` },
    xAxis: categoryAxis(t, names),
    yAxis: valueAxis(t, '%', { min: 0, max: target ? 100 : undefined }),
    series: [{
      type: 'bar', data: values, barMaxWidth: 28, itemStyle: { color: t.s4, borderRadius: [4, 4, 0, 0] },
      label: { show: true, position: target ? 'insideBottom' : 'top', color: target ? '#fff' : t.text, formatter: (p: any) => fmt(p.value, digits) },
      markLine: target ? {
        silent: true, symbol: 'none', lineStyle: { color: t.text, width: 1, type: 'dashed' },
        label: { show: false }, data: [{ yAxis: target }],
      } : undefined,
    }],
  }
}
const coverOption = computed(() => bandQ.value && bandBars(bandQ.value.monthly.map((r) => monthLabel(r.month)), bandQ.value.monthly.map((r) => r.inside), 0, bandQ.value.target))
const reliabilityOption = computed(() => bandQ.value && bandBars(bandQ.value.reliability.map((r) => WIDTHS[r.key]), bandQ.value.reliability.map((r) => r.abs_err), 1))

// уточнення протягом доби: D-1 LightGBM проти найсвіжіших запусків
const intra = computed(() => metrics.value?.intraday ?? null)
const intraOption = computed(() => {
  const t = tokens.value
  const X = intra.value
  if (!X) return null
  const bar = (name: string, key: 'd1' | 'fc', color: string) => ({
    type: 'bar', name, data: X.hours.map((r) => r[key]), barMaxWidth: 28, barGap: '10%',
    itemStyle: { color, borderRadius: [4, 4, 0, 0] },
    label: { show: true, position: 'top', color: t.text2, fontSize: 11, formatter: (p: any) => fmt(p.value, 1) },
  })
  return {
    ...base(t),
    legend: { ...base(t).legend, icon: 'roundRect', itemHeight: 10, itemWidth: 10 },
    tooltip: { ...base(t).tooltip, ...axisTooltip(t, (v) => `Години ${v}`, '%', 2) },
    xAxis: categoryAxis(t, X.hours.map((r) => r.label)),
    yAxis: valueAxis(t, 'nMAE, %', { min: 0 }),
    series: [bar('D-1 з LightGBM', 'd1', t.s4), bar('Уточнений прогноз', 'fc', t.s3)],
  }
})

// D-1 проти ранкового оновлення: ті самі години після 07:00 AEST
const upd = computed(() => metrics.value?.update ?? null)
const D1_NAME = 'D-1 · видача 11:00 напередодні'
const UPD_NAME = 'Оновлення · видача 07:00 у добу D'
function pairSeries(t: Tokens, d1: (number | null)[], up: (number | null)[], horizontal: boolean) {
  const radius = horizontal ? [0, 4, 4, 0] : [4, 4, 0, 0]
  // підписи лише на горизонтальних смугах; у вертикальних парах вони злипаються — значення в таблиці
  const lbl = { show: horizontal, position: 'right', color: t.text2, fontSize: 11, formatter: (p: any) => fmt(p.value, 1) }
  return [
    { type: 'bar', name: D1_NAME, data: d1, barMaxWidth: 12, barGap: '20%', itemStyle: { color: t.s1, borderRadius: radius }, label: lbl },
    { type: 'bar', name: UPD_NAME, data: up, barMaxWidth: 12, itemStyle: { color: t.s3, borderRadius: radius }, label: lbl },
  ]
}
const updModelsOption = computed(() => {
  const t = tokens.value
  const U = upd.value
  if (!U) return null
  const rows = [...U.rows].reverse() // найкраще оновлення — зверху
  return {
    ...base(t),
    legend: { ...base(t).legend, icon: 'roundRect', itemHeight: 10, itemWidth: 10 },
    grid: { left: 8, right: 40, top: 36, bottom: 8, containLabel: true },
    tooltip: {
      ...base(t).tooltip, trigger: 'axis', axisPointer: { type: 'shadow', shadowStyle: { color: t.grid, opacity: 0.4 } },
      formatter: (ps: any[]) => {
        const r = rows[ps[0].dataIndex]
        return `<div style="color:${t.text2};margin-bottom:4px">${esc(r.label)}</div>`
          + `<b>${fmt(r.nmae_d1, 2)} → ${fmt(r.nmae_update, 2)} %</b> <span style="color:${t.text2}">nMAE</span><br>`
          + `<b>${signed(-r.gain, 1)} %</b> <span style="color:${t.text2}">відносна зміна похибки</span>`
      },
    },
    xAxis: valueAxis(t, '', { axisLabel: { color: t.text2, formatter: '{value} %' } }),
    yAxis: categoryAxis(t, rows.map((r) => r.label), { axisLine: { show: false } }),
    series: pairSeries(t, rows.map((r) => r.nmae_d1), rows.map((r) => r.nmae_update), true),
  }
})
const updMonthlyOption = computed(() => {
  const t = tokens.value
  const M = upd.value?.monthly
  if (!M) return null
  return {
    ...base(t),
    legend: { ...base(t).legend, icon: 'roundRect', itemHeight: 10, itemWidth: 10 },
    tooltip: { ...base(t).tooltip, ...axisTooltip(t, (v) => `Ансамбль · ${v}`, '%', 2) },
    xAxis: categoryAxis(t, M.months.map(monthLabel)),
    yAxis: valueAxis(t, 'nMAE, %', { min: 0 }),
    series: pairSeries(t, M.d1, M.update, false),
  }
})
const lgbmGain = computed(() => upd.value?.rows.find((r) => r.model === 'ens_lgbm') ?? null)
const ensGain = computed(() => upd.value?.rows.find((r) => r.model === 'ensemble') ?? null)

// 7.1–7.2: погода проти моделі станції, тип дня
const dec = computed(() => metrics.value?.decomposition ?? null)
const decOption = computed(() => {
  const t = tokens.value
  const D = dec.value
  if (!D) return null
  const cats = D.groups.map((g) => `${g.label}\n${g.n_days} діб`)
  const bar = (name: string, key: 'total' | 'weather' | 'station', color: string) => ({
    type: 'bar', name, data: D.groups.map((g) => g[key]), barMaxWidth: 22, barGap: '15%',
    itemStyle: { color, borderRadius: [4, 4, 0, 0] },
    label: { show: true, position: 'top', color: t.text2, fontSize: 11, formatter: (p: any) => fmt(p.value, 1) },
  })
  return {
    ...base(t),
    legend: { ...base(t).legend, icon: 'roundRect', itemHeight: 10, itemWidth: 10 },
    grid: { ...base(t).grid, top: 72 },
    tooltip: { ...base(t).tooltip, ...axisTooltip(t, (v) => String(v).replace('\n', ', '), '%', 2) },
    xAxis: categoryAxis(t, cats, { axisLabel: { color: t.text2, lineHeight: 16 } }),
    yAxis: valueAxis(t, 'nMAE, %', { min: 0 }),
    series: [
      bar('Загальна', 'total', t.s1),
      bar('Погода: NWP − супутник', 'weather', t.s2),
      bar('Модель: супутник − факт', 'station', t.s3),
    ],
  }
})
const allDays = computed(() => dec.value?.groups.find((g) => g.key === 'all') ?? null)
const typeRange = computed(() => {
  const v = (dec.value?.type_matrix.rows ?? []).filter((r) => r.kind !== 'baseline').flatMap((r) => r.nmae).filter((x): x is number => x !== null)
  return { min: Math.min(...v), max: Math.max(...v) }
})
const stopsAdj = computed(() => metrics.value?.stops ?? null)
const STOP_ROWS = [
  { key: 'daily_nmae', label: 'Добова енергія: nMAE, %', signed: false },
  { key: 'daily_nmbe', label: 'Добова енергія: зміщення, %', signed: true },
  { key: 'hourly_nmae', label: 'Погодинно: nMAE, %', signed: false },
  { key: 'hourly_nmbe', label: 'Погодинно: зміщення, %', signed: true },
] as const

const historyOption = computed(() => {
  const t = tokens.value
  const H = metrics.value?.history
  if (!H) return null
  const order = ['ecmwf_ifs', 'climatology', 'persistence']
  const colors = [t.s1, t.s2, t.s3]
  const rows = order.map((m) => H.rows.find((r) => r.model === m)).filter(Boolean) as typeof H.rows
  return {
    ...base(t),
    legend: { ...base(t).legend, icon: 'roundRect', itemHeight: 10, itemWidth: 10 },
    tooltip: { ...base(t).tooltip, ...axisTooltip(t, (v) => `Період ${v}`, '%', 1) },
    xAxis: categoryAxis(t, H.periods),
    yAxis: valueAxis(t, 'nMAE, %', { min: 0 }),
    series: rows.map((r, i) => ({
      type: 'bar', name: r.label, data: r.nmae, barMaxWidth: 20, barGap: '15%',
      itemStyle: { color: colors[i], borderRadius: [4, 4, 0, 0] },
      label: i === 0 ? { show: true, position: 'top', color: t.text, formatter: (p: any) => fmt(p.value, 1) } : undefined,
    })),
  }
})

// «Режими потужності» й «Аварійні зупинки» — одна часова лінія: однаковий діапазон осі X
// (усі доби з даними, а не лише доби з аваріями) і фіксоване ліве поле, щоб дати збігалися по вертикалі.
const DAY_MS = 86_400_000
const timeline = computed(() => {
  const R = reg.value
  if (!R) return null
  const ts = [R.index.t, R.outage_hours.t].filter((a) => a.length > 0)
  if (!ts.length) return null
  const first = Math.min(...ts.map((a) => a[0]!))
  const last = Math.max(...ts.map((a) => a[a.length - 1]!))
  return {
    min: Math.floor(first / DAY_MS) * DAY_MS,
    max: Math.floor(last / DAY_MS) * DAY_MS + DAY_MS,
    grid: { left: 44, right: 16, top: 32, bottom: 28, containLabel: false },
  }
})

const regimeOption = computed(() => {
  const t = tokens.value
  const R = reg.value
  const L = timeline.value
  if (!R || !L) return null
  const day = (iso: string) => Date.parse(`${iso}T00:00:00Z`)
  const bands = R.regimes.map((r) => [
    { name: r.exclude ? '' : `режим ${r.name}${r.availability ? ` · ${Math.round(r.availability * 100)} %` : ''}`, xAxis: day(r.start),
      itemStyle: { color: r.exclude ? t.wash : 'transparent' } },
    { xAxis: r.end ? day(r.end) + 86_400_000 : R.index.t[R.index.t.length - 1] },
  ])
  const biggest = R.steps.reduce<number>((k, s, i) => (Math.abs(s.change) > Math.abs(R.steps[k]?.change ?? 0) ? i : k), 0)
  return {
    ...base(t),
    ...single(t),
    tooltip: {
      ...base(t).tooltip, trigger: 'item',
      formatter: (p: any) => `<b>${fmt(p.value[1], 2)}</b> <span style="color:${t.text2}">індекс доступності · ${isoDay(p.value[0])}</span>`,
    },
    grid: L.grid,
    xAxis: timeAxis(t, { min: L.min, max: L.max }),
    yAxis: valueAxis(t, '', { min: 0, max: 1.3 }),
    series: [{
      type: 'scatter', name: 'Індекс доби', symbolSize: 5,
      data: R.index.t.map((x, i) => [x, R.index.value[i]]),
      itemStyle: { color: t.s1, opacity: 0.55 },
      markArea: { silent: true, label: { color: t.text2, position: 'insideTopLeft', fontSize: 11 }, data: bands },
      markLine: {
        silent: true, symbol: 'none', lineStyle: { color: t.text2, width: 1, type: 'solid' },
        label: { color: t.text2, fontSize: 11, formatter: (p: any) => p.name },
        // підпис лише в найбільшого стрибка; решта — у таблиці та підказці
        data: R.steps.map((s, i) => ({
          xAxis: day(s.day), name: `${s.day} ${signed(100 * s.change, 0)} %`,
          label: { show: i === biggest, position: 'insideEndTop' },
        })),
      },
    }],
  }
})

const outageOption = computed(() => {
  const t = tokens.value
  const R = reg.value
  const L = timeline.value
  if (!R || !L) return null
  return {
    ...base(t),
    ...single(t),
    tooltip: {
      ...base(t).tooltip, trigger: 'item',
      formatter: (p: any) => `<b>${p.value[1]} год</b> <span style="color:${t.text2}">аварійних світлих годин · ${isoDay(p.value[0])}</span>`,
    },
    grid: L.grid,
    xAxis: timeAxis(t, { min: L.min, max: L.max }),
    yAxis: valueAxis(t, '', { min: 0, minInterval: 1 }),
    series: [{
      type: 'bar', name: 'Аварійні години', barMaxWidth: 3,
      data: R.outage_hours.t.map((x, i) => [x, R.outage_hours.hours[i]]).filter((d) => d[1] > 0),
      itemStyle: { color: t.serious, borderRadius: [2, 2, 0, 0] },
    }],
  }
})
// зупинки: тривалість і година початку; режим B — акцент, решта — сірий контекст
const outB = computed(() => out.value?.summary.find((r) => r.regime === 'B') ?? null)
const DUR_MAX = 120
const durBins = Array.from({ length: (DUR_MAX - 15) / 5 + 1 }, (_, i) => 15 + 5 * i)
const durLabels = [...durBins.map(String), `> ${DUR_MAX}`]
const hourBins = Array.from({ length: 13 }, (_, i) => 5 + i) // 05…17
function binCounts(key: (e: Outages['events'][number]) => number, n: number) {
  const b = Array(n).fill(0), o = Array(n).fill(0)
  for (const e of out.value?.events ?? []) {
    const k = key(e)
    if (k < 0 || k >= n) continue
    ;(e.regime === 'B' ? b : o)[k]++
  }
  return { b, o }
}
const durCounts = computed(() => binCounts((e) => (e.minutes > DUR_MAX ? durBins.length : (e.minutes - 15) / 5), durLabels.length))
const hourCounts = computed(() => binCounts((e) => e.hour - hourBins[0]!, hourBins.length))
function histOption(labels: string[], c: { b: number[]; o: number[] }, xName: string, header: (v: string) => string) {
  const t = tokens.value
  const peak = Math.max(...c.b)
  return {
    ...base(t),
    legend: { ...base(t).legend, icon: 'roundRect', itemHeight: 10, itemWidth: 10 },
    grid: { left: 8, right: 16, top: 40, bottom: 24, containLabel: true },
    tooltip: { ...base(t).tooltip, ...axisTooltip(t, (v) => header(String(v)), 'зуп.', 0) },
    xAxis: categoryAxis(t, labels, { name: xName, nameLocation: 'middle', nameGap: 28, nameTextStyle: { color: t.text2 } }),
    yAxis: valueAxis(t, '', { minInterval: 1 }),
    series: [
      { type: 'bar', name: 'Режим B', stack: 'n', data: c.b, barMaxWidth: 18, itemStyle: { color: t.s1 },
        label: { show: true, position: 'top', color: t.text, formatter: (p: any) => (p.value === peak ? String(p.value) : '') } },
      { type: 'bar', name: 'Режим A і перехідний період', stack: 'n', data: c.o, barMaxWidth: 18, itemStyle: { color: t.muted, borderRadius: [3, 3, 0, 0] } },
    ],
  }
}
const durOption = computed(() => out.value ? histOption(durLabels, durCounts.value, 'тривалість, хв', (v) => `Тривалість ${v} хв`) : null)
const hourOption = computed(() => out.value
  ? histOption(hourBins.map((h) => `${String(h).padStart(2, '0')}:00`), hourCounts.value, 'початок, AEST', (v) => `Початок ${v}–${v.slice(0, 2)}:59`)
  : null)

const outageStats = computed(() => {
  const R = reg.value
  if (!R) return null
  const total = R.outage_hours.hours.reduce((a, b) => a + b, 0)
  const days = R.outage_hours.hours.filter((h) => h > 0).length
  return { total, days }
})
</script>

<template>
  <div>
    <div class="grid two">
      <ChartCard title="Де помиляється ансамбль: nMAE" sub="Година доби (кінець години, AEST) × місяць, тестовий період. Насиченіший колір — більша похибка.">
        <EChart v-if="heatNmae" :option="heatNmae" :height="420" label="Теплова карта nMAE ансамблю: година × місяць" />
        <template #table>
          <table v-if="metrics">
            <thead><tr><th>Година</th><th v-for="m in metrics.heatmap.months" :key="m" class="num">{{ monthLabel(m) }}</th></tr></thead>
            <tbody><tr v-for="(row, i) in metrics.heatmap.nmae" :key="i"><td>{{ metrics.heatmap.hours[i] }}:00</td><td v-for="(v, j) in row" :key="j" class="num">{{ fmt(v, 1) }}</td></tr></tbody>
          </table>
        </template>
      </ChartCard>
      <ChartCard title="Систематичне зміщення ансамблю" sub="Середнє (прогноз − факт), % доступної потужності. Червоне — перепрогноз, синє — недопрогноз.">
        <EChart v-if="heatBias" :option="heatBias" :height="420" label="Теплова карта зміщення ансамблю: година × місяць" />
        <template #table>
          <table v-if="metrics">
            <thead><tr><th>Година</th><th v-for="m in metrics.heatmap.months" :key="m" class="num">{{ monthLabel(m) }}</th></tr></thead>
            <tbody><tr v-for="(row, i) in metrics.heatmap.nmbe" :key="i"><td>{{ metrics.heatmap.hours[i] }}:00</td><td v-for="(v, j) in row" :key="j" class="num">{{ signed(v, 1) }}</td></tr></tbody>
          </table>
        </template>
      </ChartCard>
    </div>

    <section v-if="metrics" class="card">
      <h2>Модель × місяць</h2>
      <p class="sub muted small">nMAE, % доступної потужності; спільні години всіх моделей за весь тестовий період (рейтинг на «Огляді» коротший через розгін корекції). Насиченіший колір — гірше; шкала — за моделями NWP. Грудень неповний.</p>
      <div class="table-scroll">
        <table>
          <thead><tr><th>Прогноз</th><th v-for="m in metrics.monthly.months" :key="m" class="num">{{ monthLabel(m) }}</th></tr></thead>
          <tbody>
            <tr v-for="r in metrics.monthly.rows" :key="r.model">
              <td>{{ r.label }}</td>
              <td v-for="(v, j) in r.nmae" :key="j" class="num" :style="cellStyle(v)">{{ fmt(v, 1) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <ChartCard v-if="cor" title="Корекція ансамблю: LightGBM і поправка за годиною"
      :sub="`nMAE по місяцях на однакових ${cor.n_hours} світлих годинах без аварій, ${cor.period.start} — ${cor.period.end}. LightGBM змінює похибку ансамблю на ${signed(-(corLgbm?.gain ?? 0), 1)} %. Навчання бачить факт лише до D-2; перші ${cor.warmup_days} діб — розгін.`">
      <EChart v-if="corOption" :option="corOption" :height="320" label="nMAE ансамблю і двох варіантів корекції по місяцях" />
      <template #table>
        <table>
          <thead><tr><th>Прогноз</th><th v-for="m in cor.monthly.months" :key="m" class="num">{{ monthLabel(m) }}</th></tr></thead>
          <tbody>
            <tr v-for="r in cor.monthly.rows" :key="r.model">
              <td>{{ r.label }}</td><td v-for="(v, j) in r.nmae" :key="j" class="num">{{ fmt(v, 2) }}</td>
            </tr>
          </tbody>
        </table>
      </template>
    </ChartCard>
    <section v-if="cor" class="card">
      <h2>Що дає корекція за весь період</h2>
      <p class="sub muted small">Інтервал — 95 %, бутстреп цілими добами. nRMSE знижується слабше за nMAE: корекція прибирає систематичні похибки, а не великі промахи через хмари.</p>
      <div class="table-scroll">
        <table>
          <thead><tr><th>Прогноз</th><th class="num">nMAE, %</th><th class="num">WAPE, %</th><th class="num">Менше за ансамбль, п. п.</th><th class="num">nRMSE, %</th><th class="num">Зміщення, %</th><th class="num">WAPE добової енергії, %</th></tr></thead>
          <tbody>
            <tr v-for="r in cor.rows" :key="r.model">
              <td>{{ r.label }}</td><td class="num">{{ fmt(r.nmae, 2) }}</td><td class="num">{{ fmt(r.wape, 1) }}</td>
              <td class="num">{{ r.gain_ci[0] === null ? '—' : `${fmt(r.gain_ci[0], 2)}…${fmt(r.gain_ci[1], 2)}` }}</td>
              <td class="num">{{ fmt(r.nrmse, 2) }}</td><td class="num">{{ signed(r.nmbe, 2) }}</td><td class="num">{{ fmt(r.daily_nmae, 1) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <div v-if="bandQ" class="grid two">
      <ChartCard title="Смуга P10–P90: чи накриває вона факт"
        :sub="`Частка світлих годин без аварій, де факт у межах смуги; ${bandQ.n_hours} годин, ${bandQ.period.start} — ${bandQ.period.end}. Загалом ${fmt(bandQ.inside, 1)} % за цілі ${bandQ.target} % (пунктир); нижче смуги ${fmt(bandQ.below, 1)} %, вище ${fmt(bandQ.above, 1)} %. За типом дня: ${bandQ.by_type.map((r) => `${r.label.toLowerCase()} — ${fmt(r.inside, 0)} %`).join(', ')}.`">
        <EChart v-if="coverOption" :option="coverOption" :height="280" label="Покриття смуги P10–P90 по місяцях" />
        <template #table>
          <table>
            <thead><tr><th>Місяць або тип дня</th><th class="num">Факт у смузі, %</th><th class="num">Ширина, %</th><th class="num">Діб</th></tr></thead>
            <tbody>
              <tr v-for="r in bandQ.monthly" :key="r.month"><td>{{ monthLabel(r.month) }}</td><td class="num">{{ fmt(r.inside, 1) }}</td><td class="num">{{ fmt(r.width, 1) }}</td><td class="num">{{ r.n_days }}</td></tr>
              <tr v-for="r in bandQ.by_type" :key="r.key"><td>{{ r.label }}</td><td class="num">{{ fmt(r.inside, 1) }}</td><td class="num">{{ fmt(r.width, 1) }}</td><td class="num">{{ r.n_days }}</td></tr>
            </tbody>
          </table>
        </template>
      </ChartCard>
      <ChartCard title="Що ширша смуга, то більша похибка"
        sub="Середній модуль похибки прогнозу LightGBM, % доступної потужності, у трьох рівних групах годин за шириною смуги. Лише години, коли Сонце вище 20°. Ширину відомо ще напередодні, тож вона попереджає про ненадійний прогноз.">
        <EChart v-if="reliabilityOption" :option="reliabilityOption" :height="280" label="Похибка прогнозу залежно від ширини смуги" />
        <template #table>
          <table>
            <thead><tr><th>Група годин</th><th class="num">Ширина, %</th><th class="num">Похибка, %</th></tr></thead>
            <tbody><tr v-for="r in bandQ.reliability" :key="r.key"><td>{{ WIDTHS[r.key] }}</td><td class="num">{{ fmt(r.width, 1) }}</td><td class="num">{{ fmt(r.abs_err, 1) }}</td></tr></tbody>
          </table>
        </template>
      </ChartCard>
    </div>

    <div v-if="intra" class="grid two">
      <ChartCard title="Уточнення протягом доби: D-1 проти свіжіших запусків"
        :sub="`Бектест: кожну годину видано за 4 години до її початку. ${intra.n_hours} світлих годин без аварій, ${intra.period.start} — ${intra.period.end}. nMAE ${fmt(intra.d1, 2)} → ${fmt(intra.fc, 2)} %; 95 % інтервал виграшу ${fmt(intra.gain_ci[0], 2)}–${fmt(intra.gain_ci[1], 2)} п. п.`">
        <EChart v-if="intraOption" :option="intraOption" :height="280" label="nMAE прогнозу D-1 і уточненого за годиною доби" />
        <template #table>
          <table>
            <thead><tr><th>Години, AEST</th><th class="num">D-1, %</th><th class="num">Уточнений, %</th><th class="num">Годин</th></tr></thead>
            <tbody><tr v-for="r in intra.hours" :key="r.label"><td>{{ r.label }}</td><td class="num">{{ fmt(r.d1, 2) }}</td><td class="num">{{ fmt(r.fc, 2) }}</td><td class="num">{{ r.n }}</td></tr></tbody>
          </table>
        </template>
      </ChartCard>
      <section class="card">
        <h2>Живі видачі</h2>
        <p class="sub muted small">Що справді видано до строку, а не відтворено за архівом. Лише завершені доби.</p>
        <table v-if="intra.live">
          <tbody>
            <tr><td>Період</td><td class="num">{{ intra.live.start }} — {{ intra.live.end }}</td></tr>
            <tr><td>Світлих годин</td><td class="num">{{ intra.live.n_hours }}</td></tr>
            <tr><td>Уточнено до строку</td><td class="num">{{ intra.live.issued }} ({{ fmt(100 * intra.live.issued / intra.live.n_hours, 0) }} %)</td></tr>
            <tr><td>На тих самих запусках, що й у бектесті</td><td class="num">{{ intra.live.on_plan }} ({{ fmt(100 * intra.live.on_plan / intra.live.n_hours, 0) }} %)</td></tr>
            <tr><td>nMAE D-1 з LightGBM, %</td><td class="num">{{ fmt(intra.live.d1, 2) }}</td></tr>
            <tr><td>nMAE уточненого, %</td><td class="num">{{ fmt(intra.live.fc, 2) }}</td></tr>
          </tbody>
        </table>
        <p v-else class="muted">Завершених діб із живими видачами ще немає.</p>
      </section>
    </div>

    <div v-if="upd" class="grid two">
      <ChartCard title="D-1 проти ранкового оновлення"
        :sub="`nMAE на однакових годинах після ${upd.issue_local} AEST (${upd.common_hours} світлих годин без аварій${upd.period ? `, ${upd.period.start} — ${upd.period.end}` : ''}). Оновлення — запуск 12z UTC за D-1 замість D-2. Ансамбль: ${fmt(ensGain?.nmae_d1, 2)} → ${fmt(ensGain?.nmae_update, 2)} % (похибка ${signed(-(ensGain?.gain ?? 0), 1)} %).${lgbmGain ? ` З LightGBM: ${fmt(lgbmGain.nmae_d1, 2)} → ${fmt(lgbmGain.nmae_update, 2)} %.` : ''}`">
        <EChart v-if="updModelsOption" :option="updModelsOption" :height="480" label="nMAE прогнозу D-1 і ранкового оновлення за моделями" />
        <template #table>
          <table>
            <thead><tr><th>Прогноз</th><th class="num">nMAE D-1, %</th><th class="num">nMAE оновл., %</th><th class="num">Зміна похибки, %</th>
              <th class="num">nRMSE D-1, %</th><th class="num">nRMSE оновл., %</th><th class="num">Зміщення D-1, %</th><th class="num">Зміщення оновл., %</th></tr></thead>
            <tbody>
              <tr v-for="r in upd.rows" :key="r.model">
                <td>{{ r.label }}</td><td class="num">{{ fmt(r.nmae_d1, 2) }}</td><td class="num">{{ fmt(r.nmae_update, 2) }}</td>
                <td class="num">{{ signed(-r.gain, 1) }}</td><td class="num">{{ fmt(r.nrmse_d1, 2) }}</td><td class="num">{{ fmt(r.nrmse_update, 2) }}</td>
                <td class="num">{{ signed(r.nmbe_d1, 2) }}</td><td class="num">{{ signed(r.nmbe_update, 2) }}</td>
              </tr>
            </tbody>
          </table>
        </template>
      </ChartCard>
      <ChartCard title="Ансамбль: D-1 і оновлення по місяцях"
        sub="nMAE ансамблю на тих самих годинах після 07:00 AEST. Грудень неповний.">
        <EChart v-if="updMonthlyOption" :option="updMonthlyOption" :height="480" label="nMAE ансамблю D-1 і ранкового оновлення по місяцях" />
        <template #table>
          <table>
            <thead><tr><th>Місяць</th><th class="num">D-1, %</th><th class="num">Оновлення, %</th></tr></thead>
            <tbody>
              <tr v-for="(m, i) in upd.monthly.months" :key="m">
                <td>{{ monthLabel(m) }}</td><td class="num">{{ fmt(upd.monthly.d1[i], 2) }}</td><td class="num">{{ fmt(upd.monthly.update[i], 2) }}</td>
              </tr>
            </tbody>
          </table>
        </template>
      </ChartCard>
    </div>

    <div v-if="dec && allDays" class="grid two">
      <ChartCard title="Звідки береться похибка ансамблю"
        :sub="`Прогноз − факт = (прогноз − модель на супутнику) + (модель на супутнику − факт). Тест ${dec.period.start} — ${dec.period.end}, ${allDays.n_hours} годин із супутником. Погода дає ${fmt(allDays.weather_share, 0)} % квадратичної похибки; зміщення частин протилежні: NWP ${signed(allDays.nmbe_weather, 1)} %, модель ${signed(allDays.nmbe_station, 1)} %. Тип дня — за індексом ясності супутника: ясно ≥ ${dec.thresholds.clear}, хмарно < ${dec.thresholds.mixed}.`">
        <EChart v-if="decOption" :option="decOption" :height="340" label="Розклад похибки ансамблю на погоду й модель станції за типом дня" />
        <template #table>
          <table>
            <thead><tr><th>Прогноз</th><th class="num">Загальна, %</th><th class="num">Погода, %</th><th class="num">Модель станції, %</th>
              <th class="num">Частка погоди в MSE, %</th><th class="num">Зміщення погоди, %</th></tr></thead>
            <tbody>
              <tr v-for="g in dec.groups" :key="g.key"><td><b>Ансамбль · {{ g.label }}</b></td><td class="num">{{ fmt(g.total, 2) }}</td><td class="num">{{ fmt(g.weather, 2) }}</td>
                <td class="num">{{ fmt(g.station, 2) }}</td><td class="num">{{ fmt(g.weather_share, 0) }}</td><td class="num">{{ signed(g.nmbe_weather, 1) }}</td></tr>
              <tr v-for="r in dec.models" :key="r.model"><td>{{ r.label }} · усі дні</td><td class="num">{{ fmt(r.total, 2) }}</td><td class="num">{{ fmt(r.weather, 2) }}</td>
                <td class="num">{{ fmt(r.station, 2) }}</td><td class="num">{{ fmt(r.weather_share, 0) }}</td><td class="num">{{ signed(r.nmbe_weather, 1) }}</td></tr>
            </tbody>
          </table>
        </template>
      </ChartCard>
      <section class="card">
        <h2>Точність за типом дня</h2>
        <p class="sub muted small">nMAE, % доступної потужності, на спільних годинах із супутником. Насиченіший колір — гірше; шкала — за моделями NWP. Мінливі дні найважчі для всіх, і саме там моделі розходяться найбільше.</p>
        <div class="table-scroll">
          <table>
            <thead><tr><th>Прогноз</th><th v-for="ty in dec.type_matrix.types" :key="ty.key" class="num">{{ ty.label }} <span class="muted">· {{ ty.n_days }} діб</span></th></tr></thead>
            <tbody>
              <tr v-for="r in dec.type_matrix.rows" :key="r.model">
                <td>{{ r.label }}</td>
                <td v-for="(v, j) in r.nmae" :key="j" class="num" :style="cellStyle(v, typeRange)">{{ fmt(v, 1) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </div>

    <ChartCard title="Довга історія: ECMWF HRES проти базових прогнозів"
      sub="nMAE за режимом потужності й роком (з березня 2024; інші моделі в архіві є лише з квітня 2026).">
      <EChart v-if="historyOption" :option="historyOption" :height="300" label="nMAE ECMWF HRES, кліматології та persistence за періодами" />
      <template #table>
        <table v-if="metrics">
          <thead><tr><th>Прогноз</th><th v-for="p in metrics.history.periods" :key="p" class="num">{{ p }}</th></tr></thead>
          <tbody><tr v-for="r in metrics.history.rows" :key="r.model"><td>{{ r.label }}</td><td v-for="(v, j) in r.nmae" :key="j" class="num">{{ fmt(v, 2) }}</td></tr></tbody>
        </table>
      </template>
    </ChartCard>

    <ChartCard title="Режими потужності"
      sub="Індекс доби = медіана (факт / модель на супутнику при 100 % обладнання) по світлих годинах без аварій. Вертикальні лінії — автоматично знайдені стрибки (усі — у таблиці); світла смуга — виключений перехідний період 13.08–03.09.2025.">
      <EChart v-if="regimeOption" :option="regimeOption" :height="300" label="Щоденний індекс доступності станції" />
      <template #table>
        <table v-if="reg">
          <thead><tr><th>Стрибок</th><th class="num">До</th><th class="num">Після</th><th class="num">Зміна</th></tr></thead>
          <tbody><tr v-for="s in reg.steps" :key="s.day"><td>{{ s.day }}</td><td class="num">{{ fmt(s.before, 2) }}</td><td class="num">{{ fmt(s.after, 2) }}</td><td class="num">{{ signed(100 * s.change, 0) }} %</td></tr></tbody>
        </table>
      </template>
    </ChartCard>

    <ChartCard title="Аварійні зупинки"
      :sub="outageStats ? `Аварійних світлих годин на добу. Усього ${outageStats.total} год за ${outageStats.days} діб: ≈0 МВт при супутниковій GHI ≥ 150 Вт/м². Ці години не входять у метрики точності прогнозу.` : ''">
      <EChart v-if="outageOption" :option="outageOption" :height="220" label="Аварійні години на добу" />
    </ChartCard>

    <div v-if="out && outB" class="grid two">
      <ChartCard title="Зупинки тривають рівно годину"
        :sub="`Зупинки ≥ ${out.min_minutes} хв. У режимі B — ${outB.n} (~${fmt(outB.per_day, 2)} на добу), з них ${outB.n_55_65} тривають 55–65 хв, медіана ${fmt(outB.median_min, 0)} хв. Облік AEMO (з ${out.meter_since.slice(0, 7)}) перевірив ${outB.checked}: у всіх лічильник теж показує нуль, тобто станція справді стояла.`">
        <EChart v-if="durOption" :option="durOption" :height="300" label="Гістограма тривалості зупинок" />
        <template #table>
          <table>
            <thead><tr><th>Тривалість, хв</th><th class="num">Режим B</th><th class="num">Режим A і перехід</th></tr></thead>
            <tbody><tr v-for="(l, i) in durLabels" :key="l"><td>{{ l }}</td><td class="num">{{ durCounts.b[i] }}</td><td class="num">{{ durCounts.o[i] }}</td></tr></tbody>
          </table>
        </template>
      </ChartCard>
      <ChartCard title="Коли починаються зупинки"
        sub="Година початку зупинки (AEST). Зупинки трапляються протягом усього світлового дня й у будь-який день тижня — це не планові роботи, а автоматика: схоже на захист із фіксованою затримкою повторного вмикання 60 хв.">
        <EChart v-if="hourOption" :option="hourOption" :height="300" label="Розподіл зупинок за годиною початку" />
        <template #table>
          <table>
            <thead><tr><th>Доба</th><th>Початок</th><th>Кінець</th><th class="num">Хв</th><th>Режим</th><th>Облік</th></tr></thead>
            <tbody>
              <tr v-for="e in [...out.events].reverse()" :key="e.day + e.start">
                <td>{{ e.day }}</td><td>{{ e.start }}</td><td>{{ e.end }}</td><td class="num">{{ e.minutes }}</td><td>{{ e.regime }}</td>
                <td>{{ e.metered === 'zero' ? 'нуль' : 'ще немає' }}</td>
              </tr>
            </tbody>
          </table>
        </template>
      </ChartCard>
    </div>

    <section v-if="stopsAdj" class="card">
      <h2>Чи враховувати зупинки в прогнозі?</h2>
      <p class="sub muted small">
        Зупинки забирають {{ fmt(stopsAdj.loss_test, 1) }} % енергії на тесті ({{ fmt(stopsAdj.loss_fixed, 1) }} % на калібруванні — там були довгі зупинки після аварії).
        Та прогноз ансамблю без поправки завищує добову енергію лише на {{ signed(stopsAdj.rows.raw.daily_nmbe, 1) }} %: NWP і так занижує опромінення
        (див. «Звідки береться похибка»), і це вже компенсує втрати. Тому множник (1 − частка втрат) лише шкодить — і погодинно, і для добової енергії.
        Виправляти зміщення варто разом (статистична корекція поверх NWP), а не по одному. Тест: {{ stopsAdj.n_days }} повних діб, усі світлі години, включно з аваріями.
      </p>
      <div class="table-scroll">
        <table>
          <thead><tr><th>Метрика</th><th class="num">Без поправки</th><th class="num">Поправка з калібрування ({{ fmt(stopsAdj.loss_fixed, 1) }} %)</th>
            <th class="num">Ковзна поправка ({{ stopsAdj.roll_days }} діб до D-2)</th></tr></thead>
          <tbody>
            <tr v-for="m in STOP_ROWS" :key="m.key">
              <td>{{ m.label }}</td>
              <td v-for="k in (['raw', 'fixed', 'rolling'] as const)" :key="k" class="num">
                <b v-if="k === 'raw'">{{ m.signed ? signed(stopsAdj.rows[k][m.key], 1) : fmt(stopsAdj.rows[k][m.key], 1) }}</b>
                <template v-else>{{ m.signed ? signed(stopsAdj.rows[k][m.key], 1) : fmt(stopsAdj.rows[k][m.key], 1) }}</template>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>
