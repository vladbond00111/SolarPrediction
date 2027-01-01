<script setup lang="ts">
import type { Live, Meta, Metrics } from '~/utils/types'

const { tokens } = useTheme()
const { data: live } = useJson<Live>('live.json')
const { data: metrics } = useJson<Metrics>('metrics.json')
const { data: meta } = useJson<Meta>('meta.json')

const focus = ref('ecmwf_ifs')
const showOthers = ref(false)
const LGBM = 'Ансамбль + LightGBM'
const INTRA = 'Уточнений прогноз'
const BAND = 'P10–P90 (LightGBM)'

const labels = computed(() => Object.fromEntries((meta.value?.models ?? []).map((m) => [m.id, m.label])))
const nwpIds = computed(() => (meta.value?.models ?? []).filter((m) => m.kind === 'nwp').map((m) => m.id))
const label = (id: string) => labels.value[id] ?? id

const last = computed(() => {
  const s = live.value?.scada
  if (!s || !s.t.length) return null
  return { t: s.t[s.t.length - 1], mw: s.mw[s.mw.length - 1] }
})

// найближча світла година, яку ще можна змінити: строк — 3 год до її початку (мітка — кінець години)
const HOUR = 3_600_000
const GATE = 4 * HOUR
const clock = ref(Date.now() + 10 * HOUR) // «настінний» AEST, як і час у JSON
let timer: ReturnType<typeof setInterval> | undefined
onMounted(() => { timer = setInterval(() => { clock.value = Date.now() + 10 * HOUR }, 30_000) })
onUnmounted(() => clearInterval(timer))
const nextHour = computed(() => {
  const d1 = live.value?.forecasts.ens_lgbm
  if (!d1) return null
  const i = d1.t.findIndex((t, k) => t - GATE >= clock.value && (d1.mw[k] ?? 0) >= 0.05)
  if (i < 0) return null
  const t = d1.t[i]!
  const X = live.value?.intraday
  const k = X?.t.indexOf(t) ?? -1
  const gate = `зміни до ${hhmm(t - GATE)}`
  const was = fmt(d1.mw[i], 1)
  return {
    label: `Можна змінити: ${dayLabel(t - HOUR)}, ${hhmm(t - HOUR)}–${hhmm(t)}`,
    value: fmt(k >= 0 ? X!.mw[k] : d1.mw[i], 1), unit: 'МВт',
    note: k >= 0 ? `було ${was}; P10–P90: ${fmt(X!.p10[k], 1)}–${fmt(X!.p90[k], 1)}; видано о ${hhmm(X!.issued[k]!)}, ${gate}` : `прогноз D-1, уточнення ще немає; ${gate}`,
  }
})

const rankPeriod = computed(() => metrics.value?.ranking_period ?? metrics.value?.period)
const tiles = computed(() => {
  const e = live.value?.energy
  if (!e) return []
  const best = metrics.value?.ranking.find((r) => r.kind === 'nwp')
  const ens = metrics.value?.ranking.find((r) => r.model === 'ensemble')
  const lgbm = metrics.value?.ranking.find((r) => r.model === 'ens_lgbm')
  const fcNow = e.today_fc_to_now.ensemble
  const diff = e.today_actual !== null && fcNow ? (100 * (e.today_actual - fcNow)) / fcNow : null
  return [
    {
      label: `Сьогодні, факт до ${e.actual_until ? hhmm(e.actual_until) : '—'}`,
      value: fmt(e.today_actual, 1), unit: 'МВт·год',
      note: `прогноз ансамблю на цей час: ${fmt(fcNow, 1)} (${signed(diff, 0)}%)`,
    },
    {
      label: 'Прогноз на сьогодні, вся доба',
      value: fmt(e.today_fc.ensemble, 0), unit: 'МВт·год',
      note: `діапазон моделей: ${fmt(Math.min(...nwpIds.value.map((m) => e.today_fc[m] ?? Infinity)), 0)}–${fmt(Math.max(...nwpIds.value.map((m) => e.today_fc[m] ?? -Infinity)), 0)}`,
    },
    {
      label: 'Прогноз D-1 на завтра',
      value: fmt(e.tomorrow_fc.ensemble, 0), unit: 'МВт·год',
      note: e.tomorrow_fc.ensemble == null ? 'ще не всі погодні моделі надійшли' : e.tomorrow_fc.ens_lgbm != null ? `ансамбль; з корекцією LightGBM — ${fmt(e.tomorrow_fc.ens_lgbm, 0)}` : 'ансамбль, запуск 12z UTC за D-2',
    },
    {
      label: `Точність на тесті (${rankPeriod.value ? monthLabel(rankPeriod.value.start.slice(0, 7)) : ''} — ${rankPeriod.value ? monthLabel(rankPeriod.value.end.slice(0, 7)) : ''})`,
      value: `${fmt(ens?.nmae, 1)} %`, unit: 'nMAE',
      note: best ? `ансамбль${lgbm ? `; з LightGBM — ${fmt(lgbm.nmae, 1)} %` : ''}; найкраща окрема модель — ${best.label}, ${fmt(best.nmae, 1)} %` : '',
    },
  ]
})

const liveOption = computed(() => {
  const t = tokens.value
  const L = live.value
  if (!L) return null
  const mid = (s: { t: number[]; mw: (number | null)[] }) => s.t.map((x, i) => [x - 1_800_000, s.mw[i]])
  const gaps = (s: { t: number[]; mw: (number | null)[] }) =>
    mid(s).flatMap((p, i, a) => (i && p[0]! - a[i - 1]![0]! > 3_600_000 ? [[p[0]! - 1, null], p] : [p]))
  const series: any[] = []
  if (showOthers.value) {
    for (const id of nwpIds.value) {
      if (id === focus.value || !L.forecasts[id]) continue
      series.push(line(label(id), mid(L.forecasts[id]), t.muted, { lineStyle: { width: 1, color: t.muted }, z: 1 }))
    }
  }
  if (L.forecasts.ensemble) series.push(line('Ансамбль', mid(L.forecasts.ensemble), t.s1, { z: 3 }))
  const b = L.band
  if (b?.t.length) series.push(range(BAND, b.t.map((x, i) => [x - 1_800_000, b.p10[i] ?? null, b.p90[i] ?? null]), t.s4))
  const lgbm = L.forecasts.ens_lgbm
  if (lgbm) series.push(line(LGBM, mid(lgbm), t.s4, { z: 3, lineStyle: { width: 2, color: t.s4, type: [6, 3] } }))
  // уточнення є лише для світлих годин: між добами розриваємо лінію
  const intra = L.intraday
  if (intra?.t.length) series.push(line(INTRA, gaps(intra), t.s3, { z: 3 }))
  if (L.forecasts[focus.value]) series.push(line(label(focus.value), mid(L.forecasts[focus.value]), t.s2, { z: 3 }))
  const dayStart = (iso: string) => Date.parse(`${iso}T00:00:00Z`)
  const tomorrow = L.days[2]
  series.push(
    line('Факт SCADA (5 хв)', L.scada.t.map((x, i) => [x, L.scada.mw[i]]), t.text, {
      z: 4,
      markLine: last.value ? {
        silent: true, symbol: 'none', label: { formatter: 'зараз', color: t.text2, position: 'insideEndTop' },
        lineStyle: { color: t.axis, width: 1, type: 'solid' }, data: [{ xAxis: last.value.t }],
      } : undefined,
      markArea: {
        silent: true, itemStyle: { color: t.grid, opacity: 0.35 },
        label: { color: t.text2, position: 'insideTop', fontSize: 11 },
        data: [[{ name: 'завтра: лише прогноз', xAxis: dayStart(tomorrow) }, { xAxis: dayStart(tomorrow) + 86_400_000 }]],
      },
    }),
  )
  return {
    ...base(t),
    legend: { ...base(t).legend, data: ['Факт SCADA (5 хв)', 'Ансамбль', ...(lgbm ? [dashed(LGBM)] : []), ...(b?.t.length ? [BAND] : []), ...(intra?.t.length ? [INTRA] : []), label(focus.value)] },
    tooltip: { ...base(t).tooltip, ...axisTooltip(t, (v) => `${dayLabel(Number(v))} ${hhmm(Number(v))} AEST`) },
    xAxis: timeAxis(t, { min: dayStart(L.days[0]), max: dayStart(tomorrow) + 86_400_000 }),
    yAxis: valueAxis(t, 'МВт', { min: 0, max: L.capacity_mw ? Math.ceil(L.capacity_mw + 1) : undefined }),
    series,
  }
})

const rankOption = computed(() => {
  const t = tokens.value
  const rows = [...(metrics.value?.ranking ?? [])].reverse()
  return {
    ...base(t),
    grid: { left: 8, right: 56, top: 8, bottom: 8, containLabel: true },
    tooltip: {
      ...base(t).tooltip, trigger: 'item',
      formatter: (p: any) => {
        const r = rows[p.dataIndex]
        return `<b>${fmt(r.nmae, 2)} %</b> <span style="color:${t.text2}">nMAE · ${esc(r.label)}</span><br>`
          + `<span style="color:${t.text2}">WAPE ${fmt(r.wape, 1)} % · nRMSE ${fmt(r.nrmse, 2)} % · зміщення ${signed(r.nmbe, 2)} % · skill ${fmt(r.skill, 2)}</span>`
      },
    },
    xAxis: valueAxis(t, '', { axisLabel: { color: t.text2, formatter: '{value} %' } }),
    yAxis: categoryAxis(t, rows.map((r) => r.label), { axisLine: { show: false } }),
    series: [{
      type: 'bar', barMaxWidth: 16,
      data: rows.map((r) => ({
        value: r.nmae,
        itemStyle: { color: r.kind === 'baseline' ? t.muted : r.kind === 'corrected' ? t.s4 : t.s1, borderRadius: [0, 4, 4, 0] },
      })),
      label: { show: true, position: 'right', color: t.text, formatter: (p: any) => `${fmt(p.value, 1)} %` },
    }],
  }
})
</script>

<template>
  <div>
    <div class="grid tiles">
      <StatTile hero label="Потужність зараз" :value="last ? fmt(last.mw, 1) : '—'" unit="МВт"
        :note="last ? `SCADA о ${hhmm(last.t)} AEST · доступно ~${fmt(live?.capacity_mw, 1)} з 20 МВт` : ''" />
      <StatTile v-if="nextHour" v-bind="nextHour" />
      <StatTile v-for="x in tiles" :key="x.label" v-bind="x" />
    </div>

    <ChartCard title="Вчора, сьогодні, завтра"
      sub="Факт — 5-хв SCADA; прогнози D-1 — середнє за годину (точка посередині години), запуск 12z UTC за D-2. Пунктир — ансамбль зі статистичною корекцією LightGBM. Уточнений прогноз враховує свіжіші запуски погодних моделей; кожну годину можна змінити не пізніше ніж за 3 години до її початку. Заливка — смуга прогнозу D-1 P10–P90: факт має потрапляти в неї приблизно у 8 світлих годинах із 10; що вона ширша, то менш надійний прогноз.">
      <template #actions>
        <label class="muted small">Модель
          <select v-model="focus">
            <option v-for="id in nwpIds" :key="id" :value="id">{{ label(id) }}</option>
          </select>
        </label>
        <button class="ghost" :aria-pressed="showOthers" @click="showOthers = !showOthers">
          {{ showOthers ? 'Сховати інші моделі' : 'Показати інші моделі' }}
        </button>
      </template>
      <EChart v-if="liveOption" :option="liveOption" :height="360" label="Факт і прогнози потужності за три доби" />
      <template #table>
        <table v-if="live">
          <thead><tr><th>Модель</th><th v-for="d in live.days" :key="d" class="num">{{ d }}, МВт·год</th></tr></thead>
          <tbody>
            <tr v-for="(s, id) in live.forecasts" :key="id">
              <td>{{ label(String(id)) }}</td>
              <td class="num">—</td>
              <td class="num">{{ fmt(live.energy.today_fc[id], 1) }}</td>
              <td class="num">{{ fmt(live.energy.tomorrow_fc[id], 1) }}</td>
            </tr>
            <tr v-if="live.intraday"><td>Уточнений прогноз</td><td v-for="d in live.days" :key="d" class="num">{{ d === live.days[0] ? '—' : fmt(live.intraday.energy[d], 1) }}</td></tr>
            <tr><td>Факт (до останньої повної години)</td><td class="num">—</td><td class="num">{{ fmt(live.energy.today_actual, 1) }}</td><td class="num">—</td></tr>
          </tbody>
        </table>
      </template>
    </ChartCard>

    <ChartCard v-if="metrics" title="Рейтинг прогнозів D-1"
      :sub="`nMAE погодинно, % від доступної потужності; ${rankPeriod?.start} — ${rankPeriod?.end}, ${metrics.ranking[0]?.n_hours} спільних світлих годин без аварій. Пурпурові — ансамбль зі статистичною корекцією, сірі — базові прогнози.${metrics.ranking_period ? ' Корекції потрібні 60 діб на розгін, тому рейтинг починається пізніше за тест.' : ''}`">
      <EChart :option="rankOption" :height="440" label="Рейтинг моделей за nMAE" />
      <template #table>
        <table>
          <thead>
            <tr><th>Прогноз</th><th class="num">nMAE, %</th><th class="num">WAPE, %</th><th class="num">nRMSE, %</th><th class="num">Зміщення, %</th>
              <th class="num">nMAE з аваріями, %</th><th class="num">Skill vs persistence</th><th class="num">WAPE добової енергії, %</th></tr>
          </thead>
          <tbody>
            <tr v-for="r in metrics.ranking" :key="r.model">
              <td>{{ r.label }}</td><td class="num">{{ fmt(r.nmae, 2) }}</td><td class="num">{{ fmt(r.wape, 1) }}</td><td class="num">{{ fmt(r.nrmse, 2) }}</td>
              <td class="num">{{ signed(r.nmbe, 2) }}</td><td class="num">{{ fmt(r.nmae_raw, 2) }}</td>
              <td class="num">{{ fmt(r.skill, 2) }}</td><td class="num">{{ fmt(r.daily_nmae, 1) }}</td>
            </tr>
          </tbody>
        </table>
      </template>
    </ChartCard>
  </div>
</template>
