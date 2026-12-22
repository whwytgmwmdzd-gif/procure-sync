<template><div ref="host" class="analytics-chart" role="img" :aria-label="label" /></template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { init, use, type EChartsCoreOption, type EChartsType } from 'echarts/core'
import { LineChart, PieChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'

use([LineChart, PieChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer])
/** 统一图表容器只加载本项目使用的图表类型。 */
const props = defineProps<{
  /** 来自业务数据的图表配置 */
  option: EChartsCoreOption
  /** 无法读取图表时的文字说明 */
  label: string
}>()
/** 图表挂载元素 */
const host = ref<HTMLDivElement>()
/** 离开路由时释放实例 */
let chart: EChartsType | undefined
/** 同时响应侧栏折叠、全屏和视口变化 */
let observer: ResizeObserver | undefined

onMounted(() => {
  if (!host.value) return
  chart = init(host.value, undefined, { renderer: 'canvas', devicePixelRatio: Math.min(devicePixelRatio, 2) })
  chart.setOption(props.option)
  observer = new ResizeObserver(() => chart?.resize())
  observer.observe(host.value)
})
watch(() => props.option, (option) => chart?.setOption(option, { notMerge: true }))
onBeforeUnmount(() => { observer?.disconnect(); chart?.dispose() })
</script>

<style scoped>
.analytics-chart { width: 100%; height: 100%; min-width: 0; min-height: 90px; }
</style>
