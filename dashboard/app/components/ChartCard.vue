<script setup lang="ts">
// Картка графіка з перемикачем «Таблиця»: кожен графік має табличного двійника.
defineProps<{ title: string; sub?: string }>()
const showTable = ref(false)
const slots = useSlots()
</script>

<template>
  <section class="card">
    <div class="card-head">
      <div class="titles">
        <h2>{{ title }}</h2>
        <div v-if="sub" class="sub">{{ sub }}</div>
      </div>
      <slot name="actions" />
      <button v-if="slots.table" class="ghost" :aria-pressed="showTable" @click="showTable = !showTable">
        {{ showTable ? 'Графік' : 'Таблиця' }}
      </button>
    </div>
    <div v-show="!showTable"><slot /></div>
    <div v-if="showTable" class="table-scroll"><slot name="table" /></div>
  </section>
</template>
