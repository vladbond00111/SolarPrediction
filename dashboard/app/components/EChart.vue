<script setup lang="ts">
// Тонка обгортка над echarts/core (без vue-echarts): init → setOption → resize → dispose.
import { init, use, type EChartsType } from 'echarts/core'
import { BarChart, CustomChart, HeatmapChart, LineChart, ScatterChart } from 'echarts/charts'
import {
  GridComponent, LegendComponent, MarkAreaComponent, MarkLineComponent,
  TooltipComponent, VisualMapComponent,
} from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'

use([
  LineChart, BarChart, CustomChart, HeatmapChart, ScatterChart, GridComponent, LegendComponent,
  MarkAreaComponent, MarkLineComponent, TooltipComponent, VisualMapComponent, CanvasRenderer,
])

const props = defineProps<{ option: Record<string, any>; height?: number; label: string }>()
const el = ref<HTMLDivElement>()
const chart = shallowRef<EChartsType>()
let ro: ResizeObserver | undefined

onMounted(() => {
  chart.value = init(el.value!)
  chart.value.setOption(props.option, true)
  ro = new ResizeObserver(() => chart.value?.resize())
  ro.observe(el.value!)
})
watch(() => props.option, (o) => chart.value?.setOption(o, true))
onBeforeUnmount(() => {
  ro?.disconnect()
  chart.value?.dispose()
})
</script>

<template>
  <div ref="el" role="img" :aria-label="label" :style="{ height: `${height ?? 320}px`, width: '100%' }" />
</template>
