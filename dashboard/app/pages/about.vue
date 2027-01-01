<script setup lang="ts">
import type { Meta } from '~/utils/types'

const { data: meta } = useJson<Meta>('meta.json')
const fresh = computed(() => {
  const f = meta.value?.freshness ?? {}
  const show = (s: string | null | undefined) => (s ? new Date(s).toISOString().slice(0, 16).replace('T', ' ') + ' UTC' : '—')
  return [
    ['SCADA AEMO (5 хв)', show(f.scada)],
    ['Останній запуск NWP', show(f.nwp_run)],
    ['Супутник (Open-Meteo)', show(f.satellite)],
    ['Супутник (CAMS, затримка 1–2 доби)', show(f.cams)],
    ['Температура й вітер (ERA5)', show(f.reanalysis)],
    ['BoM (Canberra Airport, Tuggeranong)', show(f.bom)],
  ]
})
</script>

<template>
  <div class="grid two">
    <section class="card">
      <h2>Що таке прогноз D-1 тут</h2>
      <p>Прогноз видається <b>о {{ meta?.d1_rule.issue_local ?? '11:00' }} AEST за добу до</b> доби поставки на всі 24 години
        ринкової доби D (00:00–24:00 AEST). Чесна емуляція: для кожної моделі береться запуск
        <b>{{ meta?.d1_rule.run ?? '12z UTC за D-2' }}</b> — він доступний в Open-Meteo щонайменше за 5 год до моменту видачі.
        Однаковий запуск у всіх моделей робить порівняння рівним.</p>
      <p><b>Ранкове оновлення</b> — запуск {{ meta?.update_rule?.run ?? '12z UTC за D-1' }}, видається о
        {{ meta?.update_rule?.issue_local ?? '07:00' }} AEST у саму добу D. З D-1 його порівнюємо лише на годинах після 07:00,
        однакових для обох прогнозів: так видно, скільки дає свіжіший запуск на коротшому горизонті.</p>
      <p>Опромінення моделі NWP → потужність станції через фізичну модель (pvlib):
        Perez → затінення рядів (GCR {{ meta?.station.gcr }}) → IAM → Faiman → PVWatts DC → інвертор з обмеженням.</p>
      <p>Параметри підібрані за ясними годинами 2024–2025 (супутник → SCADA):
        нахил {{ meta?.station.tilt_deg }}°, азимут {{ meta?.station.azimuth_deg }}° (на північ),
        ефективні втрати DC {{ meta ? Math.round(meta.station.dc_loss * 100) : '—' }} %.</p>
    </section>

    <section class="card">
      <h2>Як рахуються метрики</h2>
      <p><b>nMAE</b> = середня |прогноз − факт| / доступна потужність режиму (зараз ~62 % від 20 МВт), лише світлі години.</p>
      <p>Години з <b>аваріями</b> (≈0 МВт при яскравому небі за супутником), застиглими значеннями та перехідний
        період 13.08–03.09.2025 виключені: прогноз погоди їх не передбачає. Колонка «nMAE з аваріями» показує
        їхній вплив.</p>
      <p>Порівняння моделей — лише на <b>спільних годинах</b> (де є всі моделі). Тестовий період —
        з {{ meta?.test_period.start ?? '2026-04-03' }} (раніше архів Single Runs має лише ECMWF HRES); параметри
        станції підібрані до нього.</p>
      <p>Базові прогнози: <b>persistence</b> — факт за D-2 (остання повна доба на момент видачі);
        <b>кліматологія</b> — ясне небо × індекс ясності генерації за 30 діб до D-2.</p>
      <p><b>Корекція ансамблю</b> вчиться на його минулих похибках, відомих до D-2; для D-1 і ранкового
        оновлення — окремо. <b>Поправка за годиною</b> — середня
        похибка цієї години за 30 діб. <b>LightGBM</b> — дерева рішень на прогнозах усіх моделей, їхньому розкиді, висоті
        Сонця, ясному небі й годині; перенавчається раз на 7 діб. Перші 60 діб — розгін без прогнозу, тому рейтинг
        на «Огляді» рахуємо для всіх прогнозів лише після нього.</p>
    </section>

    <section class="card">
      <h2>Режими потужності</h2>
      <table v-if="meta">
        <thead><tr><th>Режим</th><th>З</th><th>По</th><th class="num">Доступність</th></tr></thead>
        <tbody>
          <tr v-for="r in meta.regimes" :key="r.name">
            <td>{{ r.exclude ? 'перехід (виключено)' : r.name }}</td><td>{{ r.start }}</td><td>{{ r.end ?? 'досі' }}</td>
            <td class="num">{{ r.availability !== null ? `${Math.round(r.availability * 100)} %` : '—' }}</td>
          </tr>
        </tbody>
      </table>
      <p class="muted small" style="margin-top:8px">З 13.08.2025 станція працює на ~60 % потужності (частина інверторів/рядів не працює:
        профіль ясного дня — «дзвін» без пласкої верхівки, тобто не обмеження експорту).</p>
    </section>

    <section class="card">
      <h2>Свіжість даних</h2>
      <table>
        <tbody><tr v-for="[k, v] in fresh" :key="k"><td>{{ k }}</td><td class="num">{{ v }}</td></tr></tbody>
      </table>
      <p class="muted small" style="margin-top:8px">Збір — GitHub Actions: щогодини SCADA та BoM; щодня о 07:00 і 11:00 AEST —
        прогнози, CAMS і ERA5.
        Супутникове опромінення — Open-Meteo (JAXA), а де його немає — CAMS (Copernicus): після 19.11.2026
        (збій JAXA) і на світанку/ввечері. Обидва — оцінки з Himawari-9, не наземні вимірювання; у ясну погоду
        розходяться на ~4 %, у хмарну — на 20–35 %.</p>
    </section>
  </div>
</template>
