<script setup lang="ts">
defineProps<{ label: string; value: string; unit?: string; note?: string; hero?: boolean }>()
</script>

<template>
  <div class="card tile">
    <div class="muted small">{{ label }}</div>
    <div :class="hero ? 'hero' : 'value'">
      {{ value }}<span v-if="unit" class="unit"> {{ unit }}</span>
    </div>
    <div v-if="note" class="muted small">{{ note }}</div>
  </div>
</template>

<style scoped>
.tile { display: flex; flex-direction: column; gap: 2px; }
.value { font-size: 26px; font-weight: 600; }
.hero { font-size: 48px; font-weight: 600; line-height: 1.1; }
.unit { font-size: 15px; font-weight: 400; color: var(--text-secondary); }
</style>
