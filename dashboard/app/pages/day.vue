<script setup lang="ts">
import type { DayData, Meta, MonthFile } from '~/utils/types'

const { tokens } = useTheme()
const { data: meta } = useJson<Meta>('meta.json')
const { data: index } = useJson<{ months: string[] }>('days/index.json')
const route = useRoute()
const router = useRouter()

const day = ref<string>(String(route.query.d ?? ''))
const focus = ref('ecmwf_ifs')
const showOthers = ref(false)
const showBaselines = ref(false)
const showUpdate = ref(false)
const UPD = 'Ансамбль · оновлення 07:00'
const LGBM = 'Ансамбль + LightGBM'
const UPD_LGBM = 'Оновлення 07:00 + LightGBM'
const BAND = 'P10–P90 (LightGBM)'
const INTRA = 'Уточнений прогноз'
const data = shallowRef<DayData | null>(null)
const loading = ref(false)
const missing = ref(false)

const labels = computed(() => Object.fromEntries((meta.value?.models ?? []).map((m) => [m.id, m.label])))
const label = (id: string) => labels.value[id] ?? id
const nwpIds = computed(() => (meta.value?.models ?? []).filter((m) => m.kind === 'nwp').map((m) => m.id))
const bounds = computed(() => {
  const ms = index.value?.months ?? []
  if (!ms.length) return { min: '', max: '' }
  const lastMonth = ms[ms.length - 1]
  return { min: `${ms[0]}-01`, max: `${lastMonth}-31` }
})

// за замовчуванням — вчора (остання доба з повним фактом)
watch(index, (ix) => {
  if (!day.value && ix?.months.length) {
    const y = new Date(Date.now() + 10 * 3600_000 - 86_400_000).toISOString().slice(0, 10)
    day.value = y
  }
}, { immediate: true })

watch(day, async (d) => {
  if (!d) return
  router.replace({ query: { d } })
  loading.value = true
  try {
    const month = await loadJson<MonthFile>(`days/${d.slice(0, 7)}.json`)
    data.value = month.days[d] ?? null
    missing.value = !data.value
  } catch {
    data.value = null
    missing.value = true
  } finally {
    loading.value = false
  }
}, { immediate: true })

function shift(n: number) {
  const t = Date.parse(`${day.value}T00:00:00Z`) + n * 86_400_000
  day.value = new Date(t).toISOString().slice(0, 10)
}

const hours = Array.from({ length: 24 }, (_, i) => `${String(i + 1).padStart(2, '0')}:00`)

const option = computed(() => {
  const t = tokens.value
  const D = data.value
  if (!D) return null
  // серії без жодного значення (напр. супутник після 19.11.2026) не показуємо взагалі
  const f = Object.fromEntries(Object.entries(D.forecasts).filter(([, v]) => v.some((x) => x !== null)))
  const series: any[] = []
  if (showOthers.value) {
    for (const id of nwpIds.value) {
      if (id === focus.value || !f[id]) continue
      series.push(line(label(id), f[id], t.muted, { lineStyle: { width: 1, color: t.muted }, z: 1 }))
    }
  }
  if (showBaselines.value) {
    for (const id of ['persistence', 'climatology']) {
      if (f[id]) series.push(line(label(id), f[id], t.muted, { lineStyle: { width: 1, color: t.muted, type: 'solid' }, z: 1 }))
    }
  }
  // модель на супутнику — орієнтир, а не прогноз: сірий пунктир
  if (f.satellite) series.push(line(label('satellite'), f.satellite, t.muted, { z: 2, lineStyle: { width: 1.5, color: t.muted, type: [4, 3] } }))
  if (f.ensemble) series.push(line('Ансамбль', f.ensemble, t.s1, { z: 3 }))
  const b = D.band
  if (b) series.push(range(BAND, b.p10.map((lo, i) => [i, lo, b.p90[i] ?? null]), t.s4))
  if (f.ens_lgbm) series.push(line(LGBM, f.ens_lgbm, t.s4, { z: 3, lineStyle: { width: 2, color: t.s4, type: [6, 3] } }))
  const intra = D.intraday
  if (intra) series.push(line(INTRA, intra.fc, t.s3, { z: 3 }))
  const upd = D.forecasts_update?.ensemble
  const hasUpd = showUpdate.value && !!upd && upd.some((x) => x !== null)
  if (hasUpd) series.push(line(UPD, upd, t.s3, { z: 3, lineStyle: { width: 1.5, color: t.s3, type: [2, 3] } }))
  const updLgbm = D.forecasts_update?.ens_lgbm
  const hasUpdLgbm = showUpdate.value && !!updLgbm && updLgbm.some((x) => x !== null)
  if (hasUpdLgbm) series.push(line(UPD_LGBM, updLgbm, t.s3, { z: 3, lineStyle: { width: 2, color: t.s3, type: [6, 3] } }))
  if (f[focus.value]) series.push(line(label(focus.value), f[focus.value], t.s2, { z: 3 }))

  // аварійні години — смуги статусного кольору (з підписом, не лише кольором)
  // година i (мітка кінця) займає відрізок від мітки i−1 до мітки i; сусідні години зливаємо
  const bands: any[] = []
  let startIdx = -1
  D.outage.forEach((o, i) => {
    if (o && startIdx < 0) startIdx = i
    if (startIdx >= 0 && (!o || i === D.outage.length - 1)) {
      const end = o ? i : i - 1
      bands.push([{ xAxis: hours[Math.max(startIdx - 1, 0)], name: 'зупинка' }, { xAxis: hours[end] }])
      startIdx = -1
    }
  })
  series.push(line('Факт SCADA', D.actual, t.text, {
    z: 4, showSymbol: true, symbolSize: 6,
    itemStyle: { color: t.text, borderColor: t.surface, borderWidth: 2 },
    markArea: bands.length ? {
      silent: true, itemStyle: { color: t.wash },
      label: { color: t.text2, position: 'insideTop', fontSize: 11 }, data: bands,
    } : undefined,
  }))
  const legend: (string | { name: string; icon: string })[] = ['Факт SCADA']
  if (f.ensemble) legend.push('Ансамбль')
  if (f.ens_lgbm) legend.push(dashed(LGBM))
  if (b) legend.push(BAND)
  if (intra) legend.push(INTRA)
  if (hasUpd) legend.push(dashed(UPD))
  if (hasUpdLgbm) legend.push(dashed(UPD_LGBM))
  if (f[focus.value]) legend.push(label(focus.value))
  if (f.satellite) legend.push(dashed(label('satellite')))
  return {
    ...base(t),
    legend: { ...base(t).legend, data: legend },
    grid: { ...base(t).grid, top: 88 }, // легенда буває у два рядки
    tooltip: { ...base(t).tooltip, ...axisTooltip(t, (v) => `${day.value}, година до ${v} AEST`) },
    xAxis: categoryAxis(t, hours, { boundaryGap: false }),
    yAxis: valueAxis(t, 'МВт', { min: 0 }),
    series,
  }
})

const scores = computed(() => {
  const s = data.value?.nmae ?? {}
  return Object.entries(s).filter(([, v]) => v !== null).sort((a, b) => (a[1]! - b[1]!))
})
const afterUpdate = computed(() => {
  const s = data.value?.nmae_after_update ?? {}
  return Object.entries(s).sort((a, b) => a[1].update - b[1].update)
})
const energy = computed(() => {
  const D = data.value
  if (!D) return null
  const sum = (a: (number | null)[]) => a.reduce<number>((x, y) => x + (y ?? 0), 0)
  // відхилення від факту: зі знаком (години гасяться) і за модулем кожної години (не гасяться);
  // лише години, де є і прогноз, і факт, — інакше поточна неповна доба дала б хибні відсотки
  const deviation = (v: (number | null)[]) => {
    let net = 0, abs = 0, fact = 0
    v.forEach((x, i) => {
      const a = D.actual[i]
      if (x === null || a === null || a === undefined) return
      net += x - a
      abs += Math.abs(x - a)
      fact += a
    })
    return fact > 0 ? { net: (100 * net) / fact, abs: (100 * abs) / fact } : null
  }
  const dev = Object.fromEntries(Object.entries(D.forecasts).map(([k, v]) => [k, deviation(v)]))
  return { dev, actual: sum(D.actual), fc: Object.fromEntries(Object.entries(D.forecasts).map(([k, v]) => [k, sum(v)])) }
})
</script>

<template>
  <div>
    <div class="filters">
      <label>Доба (AEST) <input v-model="day" type="date" :min="bounds.min" :max="bounds.max"></label>
      <button aria-label="Попередня доба" @click="shift(-1)">←</button>
      <button aria-label="Наступна доба" @click="shift(1)">→</button>
      <label>Модель
        <select v-model="focus"><option v-for="id in nwpIds" :key="id" :value="id">{{ label(id) }}</option></select>
      </label>
      <button class="ghost" :aria-pressed="showOthers" @click="showOthers = !showOthers">Інші моделі</button>
      <button class="ghost" :aria-pressed="showBaselines" @click="showBaselines = !showBaselines">Базові прогнози</button>
      <button class="ghost" :aria-pressed="showUpdate" @click="showUpdate = !showUpdate">Оновлення 07:00</button>
    </div>

    <ChartCard :title="`Прогноз D-1 і факт · ${day}`"
      sub="Година з міткою кінця (01:00 = 00:00–01:00 AEST). Прогноз D-1 — запуск 12z UTC за D-2; уточнений прогноз — найсвіжіші запуски, доступні за 4 години до початку кожної години. Пурпуровий пунктир — прогноз із корекцією LightGBM, заливка — його смуга P10–P90 для D-1; сірий — модель станції на фактичному супутниковому опроміненні (межа якості моделі, не прогноз).">
      <p v-if="missing && !loading" class="muted">Для цієї доби немає даних.</p>
      <EChart v-if="option" :option="option" :height="410" :label="`Прогнози і факт за ${day}`" :style="{ opacity: loading ? 0.5 : 1 }" />
      <p v-if="data?.intraday?.nmae" class="small muted">
        Уточнений прогноз: nMAE <b>{{ fmt(data.intraday.nmae.fc, 1) }} %</b> проти {{ fmt(data.intraday.nmae.d1, 1) }} % у D-1 з LightGBM на тих самих годинах{{ data.intraday.issued.some((x) => x) ? '' : ' (відтворено за архівом: живі видачі почалися 02.01.2027)' }}.
      </p>
      <p v-if="data?.stops?.length" class="small muted">
        Зупинки станції (5-хв SCADA):
        <span v-for="(s, i) in data.stops" :key="s.start">{{ i ? '; ' : '' }}<b>{{ s.start }}–{{ s.end }}</b> ({{ s.minutes }} хв, облік AEMO: {{ s.metered === 'zero' ? 'теж нуль' : 'ще не опубліковано' }})</span>.
      </p>
      <template #table>
        <table v-if="data">
          <thead><tr><th>Година</th><th class="num">Факт</th><th class="num">QC</th>
            <th v-for="(v, id) in data.forecasts" :key="id" class="num">{{ label(String(id)) }}</th>
            <template v-if="data.band"><th class="num">P10 (LightGBM)</th><th class="num">P90 (LightGBM)</th></template>
            <template v-if="data.intraday"><th class="num">{{ INTRA }}</th><th class="num">Видано, AEST</th></template>
            <th v-if="data.forecasts_update?.ensemble" class="num">{{ UPD }}</th>
            <th v-if="data.forecasts_update?.ens_lgbm" class="num">{{ UPD_LGBM }}</th></tr></thead>
          <tbody>
            <tr v-for="(h, i) in hours" :key="h">
              <td>{{ h }}</td><td class="num">{{ fmt(data.actual[i], 2) }}</td>
              <td class="num">{{ data.outage[i] ? 'аварія' : data.qc_ok[i] ? '✓' : '—' }}</td>
              <td v-for="(v, id) in data.forecasts" :key="id" class="num">{{ fmt(v[i], 2) }}</td>
              <template v-if="data.band"><td class="num">{{ fmt(data.band.p10[i], 2) }}</td><td class="num">{{ fmt(data.band.p90[i], 2) }}</td></template>
              <template v-if="data.intraday"><td class="num">{{ fmt(data.intraday.fc[i], 2) }}</td><td class="num">{{ data.intraday.issued[i] ?? '—' }}</td></template>
              <td v-if="data.forecasts_update?.ensemble" class="num">{{ fmt(data.forecasts_update.ensemble[i], 2) }}</td>
              <td v-if="data.forecasts_update?.ens_lgbm" class="num">{{ fmt(data.forecasts_update.ens_lgbm[i], 2) }}</td>
            </tr>
          </tbody>
        </table>
      </template>
    </ChartCard>

    <section v-if="data" class="card">
      <h2>Похибка за добу</h2>
      <p class="sub muted small">nMAE по світлих годинах без аварій, % від доступної потужності ({{ fmt(data.capacity_mw, 1) }} МВт). Bias — середнє (прогноз − факт) на тих самих годинах: «+» — завищив, «−» — занизив. Енергія й відхилення — за всю добу, разом з аваріями, % від фактичної енергії: звичайне порівнює суми за добу, тож похибки різних годин гасяться; WAPE — сума |прогноз − факт| кожної години, тож не гасяться.</p>
      <table>
        <thead><tr><th>Прогноз</th><th class="num">nMAE, %</th><th class="num">Bias, %</th><th class="num">Енергія, МВт·год</th><th class="num">Відхилення від факту, %</th><th class="num">WAPE (відхилення за модулем), %</th></tr></thead>
        <tbody>
          <tr><td><b>Факт SCADA</b></td><td class="num">—</td><td class="num">—</td><td class="num">{{ fmt(energy?.actual, 1) }}</td><td class="num">—</td><td class="num">—</td></tr>
          <tr v-for="[id, v] in scores" :key="id">
            <td>{{ label(id) }}</td><td class="num">{{ fmt(v, 1) }}</td>
            <td class="num">{{ signed(data.nmbe?.[id], 1) }}</td>
            <td class="num">{{ fmt(energy?.fc[id], 1) }}</td>
            <td class="num">{{ signed(energy?.dev[id]?.net, 1) }}</td>
            <td class="num">{{ fmt(energy?.dev[id]?.abs, 1) }}</td>
          </tr>
        </tbody>
      </table>
    </section>

    <section v-if="afterUpdate.length" class="card">
      <h2>Після 07:00: D-1 проти ранкового оновлення</h2>
      <p class="sub muted small">nMAE на тих самих світлих годинах після видачі оновлення, % доступної потужності. Одна доба — шумна оцінка; середнє за тест — у розділі «Аналіз».</p>
      <table>
        <thead><tr><th>Прогноз</th><th class="num">D-1, %</th><th class="num">Оновлення, %</th><th class="num">Різниця, п. п.</th></tr></thead>
        <tbody>
          <tr v-for="[id, v] in afterUpdate" :key="id">
            <td>{{ id === 'ensemble' ? 'Ансамбль' : label(id) }}</td><td class="num">{{ fmt(v.d1, 1) }}</td><td class="num">{{ fmt(v.update, 1) }}</td>
            <td class="num">{{ signed(v.update - v.d1, 1) }}</td>
          </tr>
        </tbody>
      </table>
    </section>
  </div>
</template>
