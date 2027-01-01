export interface Series { t: number[]; mw: (number | null)[] }
export interface ModelInfo { id: string; label: string; kind: 'nwp' | 'ensemble' | 'corrected' | 'baseline'; optional: boolean }
export interface Meta {
  generated_at: string
  station: { name: string; duid: string; region: string; ac_mw: number; dc_mwp: number; tilt_deg: number; azimuth_deg: number; gcr: number; dc_loss: number; shade_factor: number; lat: number; lon: number }
  regimes: { name: string; start: string; end: string | null; exclude: boolean; availability: number | null }[]
  models: ModelInfo[]
  test_period: { start: string }
  d1_rule: { issue_local: string; run: string }
  update_rule: { issue_local: string; run: string }
  freshness: Record<string, string | null>
  attribution: { name: string; text: string; url: string }[]
}
export interface Live {
  generated_at: string
  today: string
  days: string[]
  capacity_mw: number | null
  scada: Series
  scada_hourly: Series & { n: number[] }
  forecasts: Record<string, Series>
  /** ранкові оновлення (лише години після видачі о 07:00 AEST) на вчора й сьогодні */
  forecasts_update: Record<string, Series>
  /** смуга P10–P90 навколо ens_lgbm; немає у файлах, створених до її появи */
  band?: { t: number[]; p10: (number | null)[]; p90: (number | null)[] } | null
  /** чинні уточнення протягом доби (журнал видач); null — для цих діб їх ще немає */
  intraday?: {
    t: number[]; d1: (number | null)[]; mw: (number | null)[]; p10: (number | null)[]; p90: (number | null)[]
    issued: number[]; energy: Record<string, number | null>
  } | null
  /** null — прогнозу ще немає (не надійшов запуск NWP) */
  energy: {
    today_actual: number | null
    actual_until?: number
    today_fc_to_now: Record<string, number | null>
    today_fc: Record<string, number | null>
    tomorrow_fc: Record<string, number | null>
  }
  weather: { station: string; t: number; air_temp_c: number | null; cloud_oktas: number | null; wind_kmh: number | null }[]
}
export interface RankRow {
  model: string; label: string; kind: string; n_hours: number
  /** немає у файлах, створених до появи метрики */
  wape?: number
  nmae: number; nrmse: number; nmbe: number; nmae_raw: number; skill: number
  n_days: number | null; daily_nmae: number | null; daily_nmbe: number | null
}
export interface Metrics {
  period: { start: string; end: string }
  common_hours: number
  /** рейтинг коротший за тест: корекції ансамблю потрібен розгін */
  ranking_period?: { start: string; end: string }
  ranking: RankRow[]
  monthly: { months: string[]; rows: { model: string; label: string; nmae: (number | null)[] }[] }
  heatmap: { model: string; hours: number[]; months: string[]; nmae: (number | null)[][]; nmbe: (number | null)[][] }
  history: { periods: string[]; rows: { model: string; label: string; nmae: (number | null)[] }[] }
  update: UpdateCmp | null
  /** немає у файлах, створених до появи корекції */
  correction?: Correction | null
  band?: BandQuality | null
  intraday?: IntradayCmp | null
  decomposition: Decomposition | null
  stops: StopsAdj | null
}
export interface CorrectionRow {
  model: string; label: string; kind: string
  wape?: number
  nmae: number; nrmse: number; nmbe: number; daily_nmae: number | null
  gain: number; gain_ci: [number | null, number | null]
}
export interface IntradayCmp {
  period: { start: string; end: string }
  n_hours: number; d1: number; fc: number; gain_ci: [number, number]; inside: number; width: number
  hours: { label: string; d1: number; fc: number; n: number }[]
  /** живі видачі за завершені доби */
  live: { start: string; end: string; n_hours: number; issued: number; on_plan: number; n_scored: number; d1: number | null; fc: number | null } | null
}
export interface BandQuality {
  period: { start: string; end: string }
  n_hours: number; target: number; inside: number; below: number; above: number; width: number
  monthly: { month: string; inside: number; width: number; n_days: number }[]
  by_type: { key: string; label: string; inside: number; width: number; n_days: number }[]
  reliability: { key: 'narrow' | 'medium' | 'wide'; width: number; abs_err: number }[]
}
export interface Correction {
  period: { start: string; end: string }
  n_hours: number; window_days: number; warmup_days: number; refit_days: number
  rows: CorrectionRow[]
  monthly: { months: string[]; rows: { model: string; label: string; nmae: (number | null)[] }[] }
}
export interface DecompRow {
  n_hours: number; n_days: number; total: number; weather: number; station: number
  nmbe_weather: number; nmbe_station: number; weather_share: number
}
export interface Decomposition {
  period: { start: string; end: string }
  thresholds: Record<string, number>
  groups: (DecompRow & { key: string; label: string })[]
  models: (DecompRow & { model: string; label: string; kind: string })[]
  type_matrix: {
    types: { key: string; label: string; n_days: number }[]
    rows: { model: string; label: string; kind: string; nmae: (number | null)[] }[]
  }
}
export interface StopsRow { hourly_nmae: number; hourly_nmbe: number; daily_nmae: number; daily_nmbe: number }
export interface StopsAdj { loss_fixed: number; loss_test: number; roll_days: number; n_days: number; rows: Record<'raw' | 'fixed' | 'rolling', StopsRow> }
export interface UpdateRow {
  model: string; label: string; kind: string
  nmae_d1: number; nmae_update: number; nrmse_d1: number; nrmse_update: number
  nmbe_d1: number; nmbe_update: number; gain: number
}
export interface UpdateCmp {
  issue_local: string
  common_hours: number
  period?: { start: string; end: string } | null
  rows: UpdateRow[]
  monthly: { months: string[]; d1: (number | null)[]; update: (number | null)[] }
}
export interface Regimes {
  index: { t: number[]; value: (number | null)[] }
  outage_hours: { t: number[]; hours: number[] }
  steps: { day: string; before: number; after: number; change: number }[]
  regimes: { name: string; start: string; end: string | null; availability: number | null; exclude: boolean }[]
}
export interface DayData {
  actual: (number | null)[]
  qc_ok: boolean[]
  outage: boolean[]
  capacity_mw: number | null
  forecasts: Record<string, (number | null)[]>
  forecasts_update?: Record<string, (number | null)[]>
  band?: { p10: (number | null)[]; p90: (number | null)[] } | null
  /** уточнення протягом доби; issued = null — відтворено бектестом, а не видано наживо */
  intraday?: {
    fc: (number | null)[]; p10: (number | null)[]; p90: (number | null)[]; issued: (string | null)[]
    nmae?: { d1: number; fc: number }
  } | null
  nmae: Record<string, number | null>
  /** bias: середнє (прогноз − факт) на тих самих годинах, що й nmae */
  nmbe?: Record<string, number | null>
  nmae_after_update?: Record<string, { d1: number; update: number }>
  stops?: Stop[]
}
export interface Stop { start: string; end: string; minutes: number; metered: 'zero' | null }
export interface OutageEvent extends Stop { day: string; hour: number; regime: string | null; pre_mw: number | null; post_mw: number | null }
export interface OutageSummary { regime: string; n: number; days: number | null; per_day: number | null; median_min: number | null; n_55_65: number; checked: number; meter_zero: number }
export interface Outages {
  min_minutes: number
  meter_since: string
  telemetry_intervals: number
  summary: OutageSummary[]
  events: OutageEvent[]
}
export interface MonthFile { days: Record<string, DayData> }
