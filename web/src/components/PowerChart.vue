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

/** 采样缺口：相邻两点的间隔明显大于常态（>2.5 倍中位或 +120 秒）就算断档 */
interface RawGap {
  a: SeriesPoint
  b: SeriesPoint
  seconds: number
}

const rawGaps = computed<RawGap[]>(() => {
  const pts = props.points
  if (pts.length < 3) return []
  const ts = pts.map((p) => new Date(p.sim_time_utc).getTime())
  const steps: number[] = []
  for (let i = 1; i < ts.length; i++) {
    const d = (ts[i] - ts[i - 1]) / 1000
    if (Number.isFinite(d) && d > 0) steps.push(d)
  }
  if (!steps.length) return []
  const sorted = [...steps].sort((x, y) => x - y)
  const med = sorted[Math.floor(sorted.length / 2)] || 60
  const thr = Math.max(med * 2.5, med + 120)
  const out: RawGap[] = []
  for (let i = 1; i < ts.length; i++) {
    const d = (ts[i] - ts[i - 1]) / 1000
    if (Number.isFinite(d) && d > thr) out.push({ a: pts[i - 1], b: pts[i], seconds: d })
  }
  return out
})

/** 点数 > 200 时降采样（每 N 点取 1，保留最后一点与缺口两端），避免挤成噪点 */
const sampled = computed(() => {
  const src = props.points
  if (src.length <= 200) return src
  const keep = new Set<number>()
  for (const g of rawGaps.value) {
    keep.add(src.indexOf(g.a))
    keep.add(src.indexOf(g.b))
  }
  const step = Math.ceil(src.length / 200)
  const out: SeriesPoint[] = []
  for (let i = 0; i < src.length; i++) {
    if (i % step === 0 || keep.has(i) || i === src.length - 1) out.push(src[i])
  }
  return out
})

const option = computed(() => {
  const data = sampled.value
  // 横轴取值用完整「MM-DD HH:mm:ss」，既保证唯一（markArea 按值匹配），
  // 也让刻度格式化能自己判断是否换了天
  const keys = data.map((p) => fmtSimClock(p.sim_time_utc))
  const breakIdx: number[] = []
  const breakKeys = new Set<string>()
  let prevDay = ''
  keys.forEach((k, i) => {
    const day = k.slice(0, 5)
    if (day && day !== prevDay) {
      breakIdx.push(i)
      breakKeys.add(k)
      prevDay = day
    }
  })
  const crossDay = breakIdx.length > 1
  const tickStep = Math.max(1, Math.floor(keys.length / 8))
  // 换天刻度：强制显示，并把两旁常规划度清掉，否则会出现「23:3805-02」粘连
  const showTick = keys.map((_, i) => i % tickStep === 0)
  if (crossDay) {
    const clear = Math.max(2, Math.round(tickStep * 0.9))
    for (const bi of breakIdx) {
      for (let j = Math.max(0, bi - clear); j <= Math.min(keys.length - 1, bi + clear); j++) {
        showTick[j] = false
      }
      showTick[bi] = true
    }
  }
  const ms = data.map((p) => new Date(p.sim_time_utc).getTime())

  const powers = data.map((p) => +p.site_power_kw.toFixed(2))
  const counts = data.map((p) => p.vehicles.length)
  const countMax = Math.max(20, Math.ceil((Math.max(...counts, 1) + 1) / 5) * 5)
  const cap = props.capacity || 60
  // 顶部留 12% 余量，避免曲线贴着上边框
  const yMax = Math.ceil((Math.max(cap, ...powers, 1) * 1.12) / 5) * 5

  /** 缺口在降采样后的位置（两端点一定被保留） */
  const gapSpans = rawGaps.value
    .map((g) => {
      const from = keys[data.indexOf(g.a)]
      const to = keys[data.indexOf(g.b)]
      return from && to ? { from, to, minutes: Math.round(g.seconds / 60) } : null
    })
    .filter((x): x is { from: string; to: string; minutes: number } => x !== null)

  const fallbackAreas = props.fallbackRanges
    .map((r) => [fmtSimClock(r.start), fmtSimClock(r.end)])
    .filter((pair) => pair[0] !== '—' && pair[1] !== '—')
    .map(([from, to]) => [
      {
        xAxis: from,
        itemStyle: { color: '#FFF7EA' },
        label: { show: true, position: 'insideTop', color: '#A55C05', fontSize: 10, formatter: '边缘接管' },
      },
      { xAxis: to },
    ])

  const gapAreas = gapSpans.map((g) => [
    {
      xAxis: g.from,
      itemStyle: { color: '#EDF0F3' },
      label: {
        show: true,
        position: 'insideTop',
        color: '#5A6675',
        fontSize: 9.5,
        formatter: `缺口 ${g.minutes} 分`,
      },
    },
    { xAxis: g.to },
  ])

  const markData = [...fallbackAreas, ...gapAreas]

  return {
    animation: false,
    grid: { left: 44, right: 42, top: 30, bottom: crossDay ? 34 : 26 },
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
        const gap = i > 0 ? (ms[i] - ms[i - 1]) / 1000 : NaN
        const dt = Number.isFinite(gap) ? (gap >= 60 ? `${Math.round(gap / 60)} 分` : `${Math.round(gap)} 秒`) : '—'
        const isGap = gapSpans.some((g) => g.to === keys[i])
        return `<div style="font-size:11px;color:#8792A0;font-family:ui-monospace,monospace">${fmtSimClock(
          p.sim_time_utc,
        )}</div>
        <div style="margin-top:4px;font-size:12.5px">
          实际总功率 <b style="font-family:ui-monospace,monospace">${fmtKw(p.site_power_kw)}</b> kW<br/>
          在充车辆 <b style="font-family:ui-monospace,monospace">${p.vehicles.length}</b> 辆<br/>
          执行序号 <span style="font-family:ui-monospace,monospace;color:#4A5563">#${p.execution_seq}</span><br/>
          距上一点 <span style="font-family:ui-monospace,monospace;color:#4A5563">${dt}</span>
          ${isGap ? '<br/><span style="color:#A55C05">此段为采样缺口，中间无执行回执</span>' : ''}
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
      data: keys,
      boundaryGap: false,
      axisLine: { lineStyle: { color: '#E4E8ED' } },
      axisTick: { show: false },
      axisLabel: {
        color: '#94A3B8',
        fontSize: 10,
        fontFamily: 'ui-monospace,monospace',
        lineHeight: 12,
        // 换天那一档强制显示日期，其余按固定步长抽稀（不靠 hideOverlap，避免把日期挤掉）
        interval: (i: number) => showTick[i] ?? false,
        formatter: (v: string) =>
          crossDay && breakKeys.has(v) ? `${v.slice(0, 5)}\n${v.slice(6, 11)}` : v.slice(6, 11),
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
        // 补上采样点：每个点就是一条执行回执，能看出哪里没数据
        showSymbol: !dense.value,
        symbol: 'circle',
        symbolSize: 2.4,
        step: 'end',
        lineStyle: { color: '#22303F', width: 1.6 },
        itemStyle: { color: '#22303F' },
        emphasis: { scale: 1.6, itemStyle: { borderColor: '#fff', borderWidth: 1.5 } },
        areaStyle: { color: 'rgba(34,48,63,0.06)' },
        z: 4,
        markArea: markData.length ? { silent: true, data: markData } : undefined,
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

/** 点太密时不画采样点，否则线看起来像虚线，会被误读成另一条序列 */
const dense = computed(() => sampled.value.length > 220)

/** 图下方的采样口径说明，缺口数由实际数据决定，没有就不提 */
const gapNote = computed(() => {
  const gaps = rawGaps.value
  if (!gaps.length) return null
  const min = Math.round(Math.min(...gaps.map((g) => g.seconds)) / 60)
  return { count: gaps.length, min: Math.max(1, min) }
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
    <p class="legend-note">
      <i class="dot" aria-hidden="true"></i>
      <template v-if="dense"
        >已抽稀到 {{ sampled.length }} 点（原始 {{ points.length }} 点），点太密不画采样点</template
      >
      <template v-else>每个点 = 一条执行回执</template>
      <template v-if="gapNote">
        <i class="gapbox" aria-hidden="true"></i>灰底 = 采样缺口<template v-if="gapNote.count > 1"
          >（≥ {{ gapNote.min }} 分，共 {{ gapNote.count }} 处）</template
        ><template v-else>（{{ gapNote.min }} 分，中间没有回执、不是 0 功率）</template>
      </template>
    </p>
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

.legend-note {
  display: flex;
  align-items: center;
  gap: 5px;
  margin: 2px 0 0 44px;
  font-size: 9.5px;
  color: var(--muted);
  line-height: 1.4;
  flex-wrap: wrap;
}

.legend-note .dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: #22303f;
  flex: none;
}

.legend-note .gapbox {
  width: 11px;
  height: 8px;
  border-radius: 2px;
  background: #edf0f3;
  border: 1px solid #e0e5ea;
  flex: none;
  margin-left: 6px;
}

.loading {
  position: absolute;
  inset: 0;
  padding: 8px 0;
}
</style>
