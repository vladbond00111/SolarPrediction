// Статичний дашборд (SPA): `npm run generate` → .output/public → статичний хостинг.
// Дані — JSON з public/data, які пише `uv run pvfb export`.
// Підкаталог (GitHub Pages: /SolarPrediction/) — змінною NUXT_APP_BASE_URL під час збирання.
export default defineNuxtConfig({
  compatibilityDate: '2026-12-01',
  ssr: false,
  devtools: { enabled: false },
  css: ['~/assets/css/main.css'],
  app: {
    head: {
      title: 'Royalla D-1 · бенчмарк прогнозу СЕС',
      htmlAttrs: { lang: 'uk' },
      meta: [
        { name: 'viewport', content: 'width=device-width, initial-scale=1' },
        { name: 'robots', content: 'noindex' },
      ],
    },
  },
})
