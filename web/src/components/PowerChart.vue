<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts/core'
import { LineChart } from 'echarts/charts'
import {
  GridComponent,
  LegendComponent,
  MarkAreaComponent,
  TooltipComponent,
} from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import type { SeriesPoint } from '@/api/types'
import { fmtKw, fmtSimClock } from '@/utils/format'

echarts.use([
  LineChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  MarkAreaComponent,
  CanvasRenderer,
])

interface FallbackRange {
  start: string
  end: string
}

const props = withDefaults(
  defineProps<{
    points: SeriesPoint[]
    capacity: number
    loading?: boolean
    height?: number
    fallbackRanges?: FallbackRange[]
  }>(),
  { loading: false, height: 236, fallbackRanges: () => [] },
)

const el = ref<HTMLDivElement | null>(null)
let chart: echarts.ECharts | null = null
let ro: ResizeObserver | null = null

/** 点数 > 200 时降采样（每 N 点取 1，保留最后一点），避免挤成噪点 */
const sampled = computed(() => {
  const src = props.points
  if (src.length <= 200) return src
  const step = Math.ceil(src.length / 200)
  const out: SeriesPoint[] = []
  for (let i = 0; i < src.length; i += step) out.push(src[i])
  const last = src[src.length - 1]
  if (out[out.length - 1] !== last) out.push(last)
  return out
})

const option = computed(() => {
  const data = sampled.value
  // 横轴只显示 HH:mm；跨天时在当天首个刻度补上日期，避免 14:43 出现两次
  let prevDay = ''
  const times = data.map((p) => {
    const t = fmtSimClock(p.sim_time_utc) // MM-DD HH:mm:ss
    const day = t.slice(0, 5)
    const hm = t.slice(6, 11)
    const label = day !== prevDay ? `${day}\n${hm}` : hm
    prevDay = day
    return label
  })
  const powers = data.map((p) => +p.site_power_kw.toFixed(2))
  const counts = data.map((p) => p.vehicles.length)
  const countMax = Math.max(20, Math.ceil((Math.max(...counts, 1) + 1) / 5) * 5)
  const cap = props.capacity || 60
  // 顶部留 12% 余量，避免曲线贴着上边框
  const yMax = Math.ceil((Math.max(cap, ...powers, 1) * 1.12) / 5) * 5

  const areas = props.fallbackRanges
    .map((r) => {
      const from = fmtSimClock(r.start).slice(6)
      const to = fmtSimClock(r.end).slice(6)
      return [{ xAxis: from }, { xAxis: to }]
    })
    .filter((pair) => pair[0].xAxis && pair[1].xAxis)

  return {
    animation: false,
    grid: { left: 44, right: 42, top: 30, bottom: 26 },
    tooltip: {
      trigger: 'axis',
      backgroundColor: '#fff',
      borderColor: '#E4E8ED',
      borderWidth: 1,
      padding: [8, 10],
      textStyle: { color: '#12181F', fontSize: 12 },
      extraCssText: 'box-shadow:0 8px 24px rgba(16,24,40,.10);border-radius:10px',
      axisPointer: { type: 'line', lineStyle: { color: '#C9D2DB', width: 1 } },
      formatter: (ps: any[]) => {
        const i = ps[0]?.dataIndex ?? 0
        const p = data[i]
        if (!p) return ''
        return `<div style="font-size:11px;color:#8792A0;font-family:ui-monospace,monospace">${fmtSimClock(
          p.sim_time_utc,
        )}</div>
        <div style="margin-top:4px;font-size:12.5px">
          实际总功率 <b style="font-family:ui-monospace,monospace">${fmtKw(p.site_power_kw)}</b> kW<br/>
          在充车辆 <b style="font-family:ui-monospace,monospace">${p.vehicles.length}</b> 辆<br/>
          执行序号 <span style="font-family:ui-monospace,monospace;color:#4A5563">#${p.execution_seq}</span>
        </div>`
      },
    },
    legend: {
      top: 0,
      left: 0,
      itemWidth: 14,
      itemHeight: 2,
      itemGap: 16,
      icon: 'roundRect',
      textStyle: { fontSize: 11, color: '#4A5563' },
      data: ['站点容量', '实际总功率', '在充车辆数'],
    },
    xAxis: {
      type: 'category',
      data: times,
      boundaryGap: false,
      axisLine: { lineStyle: { color: '#E4E8ED' } },
      axisTick: { show: false },
      axisLabel: {
        color: '#94A3B8',
        fontSize: 10,
        fontFamily: 'ui-monospace,monospace',
        interval: Math.max(0, Math.floor(times.length / 8) - 1),
        hideOverlap: true,
        lineHeight: 12,
      },
    },
    yAxis: [
      {
        type: 'value',
        min: 0,
        max: yMax,
        name: 'kW',
        nameTextStyle: { color: '#A8B1BC', fontSize: 9, padding: [0, 0, 0, -24] },
        splitLine: { lineStyle: { color: '#E9EDF1' } },
        axisLabel: { color: '#94A3B8', fontSize: 10, fontFamily: 'ui-monospace,monospace' },
      },
      {
        type: 'value',
        min: 0,
        max: countMax,
        interval: 5,
        name: '辆',
        nameTextStyle: { color: '#A8B1BC', fontSize: 9, padding: [0, -18, 0, 0] },
        splitLine: { show: false },
        axisLabel: { color: '#94A3B8', fontSize: 10, fontFamily: 'ui-monospace,monospace' },
      },
    ],
    series: [
      {
        name: '站点容量',
        type: 'line',
        data: data.map(() => cap),
        showSymbol: false,
        lineStyle: { color: '#D9A5B3', width: 1.4, type: [5, 4] },
        itemStyle: { color: '#D9A5B3' },
        silent: true,
        z: 2,
      },
      {
        name: '实际总功率',
        type: 'line',
        yAxisIndex: 0,
        data: powers,
        showSymbol: false,
        step: 'end',
        lineStyle: { color: '#22303F', width: 1.6 },
        itemStyle: { color: '#22303F' },
        areaStyle: { color: 'rgba(34,48,63,0.06)' },
        z: 4,
        markArea: areas.length
          ? {
              silent: true,
              itemStyle: { color: '#FFF7EA' },
              label: {
                show: true,
                position: 'insideTop',
                color: '#A55C05',
                fontSize: 10,
                formatter: '边缘接管',
              },
              data: areas,
            }
          : undefined,
      },
      {
        name: '在充车辆数',
        type: 'line',
        yAxisIndex: 1,
        data: counts,
        showSymbol: false,
        lineStyle: { color: '#8792A0', width: 1.1, type: [3, 3] },
        itemStyle: { color: '#8792A0' },
        z: 3,
      },
    ],
  }
})

function render() {
  if (!el.value) return
  if (!chart) chart = echarts.init(el.value, undefined, { renderer: 'canvas' })
  chart.setOption(option.value as never, { notMerge: true })
}

onMounted(() => {
  render()
  ro = new ResizeObserver(() => chart?.resize())
  if (el.value) ro.observe(el.value)
})

watch(option, render, { deep: false })

onBeforeUnmount(() => {
  ro?.disconnect()
  chart?.dispose()
  chart = null
})
</script>

<template>
  <div class="chart-wrap">
    <div ref="el" class="chart" :style="{ height: `${height}px` }"></div>
    <div v-if="loading && !points.length" class="loading">
      <div class="skeleton" style="height: 100%"></div>
    </div>
  </div>
</template>

<style scoped>
.chart-wrap {
  position: relative;
}

.chart {
  width: 100%;
}

.loading {
  position: absolute;
  inset: 0;
  padding: 8px 0;
}
</style>
