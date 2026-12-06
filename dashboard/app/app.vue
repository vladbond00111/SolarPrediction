<script setup lang="ts">
import type { Meta } from '~/utils/types'

const { theme, toggle } = useTheme()
const { data: meta } = useJson<Meta>('meta.json')
const updated = computed(() => {
  const g = meta.value?.generated_at
  return g ? new Date(g).toLocaleString('uk-UA', { dateStyle: 'short', timeStyle: 'short' }) : ''
})
</script>

<template>
  <div class="wrap">
    <header class="topbar">
      <div>
        <h1>Royalla Solar Farm · прогноз D-1</h1>
        <div class="muted small">
          AEMO {{ meta?.station.duid ?? 'ROYALLA1' }} · {{ meta?.station.region ?? 'NSW1' }} ·
          20 МВт AC · усі години — AEST (UTC+10)
        </div>
      </div>
      <nav aria-label="Розділи">
        <NuxtLink to="/">Огляд</NuxtLink>
        <NuxtLink to="/day">День</NuxtLink>
        <NuxtLink to="/analysis">Аналіз</NuxtLink>
        <NuxtLink to="/about">Метод і дані</NuxtLink>
      </nav>
      <div class="spacer" />
      <span v-if="updated" class="muted small">оновлено {{ updated }}</span>
      <button class="ghost" :aria-label="`Тема: ${theme}`" @click="toggle">
        {{ theme === 'dark' ? 'Світла тема' : 'Темна тема' }}
      </button>
    </header>

    <NuxtPage />

    <footer class="footer">
      <div v-if="meta">
        <span v-for="(a, i) in meta.attribution" :key="a.name">
          <a :href="a.url" target="_blank" rel="noopener">{{ a.text }}</a><span v-if="i < meta.attribution.length - 1"> · </span>
        </span>
      </div>
      <div>Некомерційний навчальний проєкт. Факт — SCADA AEMO (5 хв), прогнози — архівні запуски NWP.</div>
    </footer>
  </div>
</template>
