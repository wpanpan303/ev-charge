<script setup lang="ts">
/**
 * 总览「运行画像」：6 个视角回答 6 个问题。
 * 每张卡都有口径说明（右上 i），空态一律「开始运行后出现」，不画 0 值假图。
 */
import { computed } from 'vue'
import EChart from './EChart.vue'
import type { Profile } from '@/utils/profile'
import { fmtKw } from '@/utils/format'

const props = defineProps<{ profile: Profile; capacity: number }>()

const NUM = '"JetBrains Mono", "SF Mono", Consolas, monospace'
const AXIS_TEXT = { fontSize: 9, color: '#94a3b8', fontFamily: NUM }
const TIP = {
  backgroundColor: '#fff',
  borderColor: '#e4e8ed',
  borderWidth: 1,
  padding: [6, 9],
  textStyle: { color: '#12181f', fontSize: 11, fontFamily: 'inherit' },
  extraCssText: 'box-shadow:0 6px 18px rgba(16,24,40,.09);border-radius:8px',
}

const p = computed(() => props.profile)

const duration = computed(() => {
  const s = Math.round(p.value.spanSeconds)
  if (!s) return '—'
  const h = Math.floor(s / 3600)
  const m = Math.round((s % 3600) / 60)
  return h ? `${h} 小时 ${m} 分` : `${m} 分钟`
})

const medianKwh = computed(() => {
  const arr = [...p.value.perStep.slice(1)].sort((a, b) => a - b)
  return arr.length ? arr[Math.floor(arr.length / 2)] : 0
})

const unmetTotal = computed(() => p.value.unmetTop.reduce((s, r) => s + r.kwh, 0))

/**
 * 横轴刻度：取值用「MM-DD HH:mm」，只有跨天时才是两行（日期 + 时刻）。
 * 换天的那一档强制显示，并清掉它两旁的常规划度 —— 否则会出现「22:5905-02」这种粘连。
 */
const dayBreaks = computed(() => {
  const keys = p.value.labelKeys
  const idx: number[] = []
  const set = new Set<string>()
  let prev = ''
  keys.forEach((k, i) => {
    const d = k.slice(0, 5)
    if (d && d !== prev) {
      idx.push(i)
      set.add(k)
      prev = d
    }
  })
  return { idx, keys: set }
})

const axisLabel = computed(() => {
  const keys = p.value.labelKeys
  const cross = p.value.crossDay
  const breaks = dayBreaks.value
  const step = Math.max(1, Math.ceil(keys.length / 6))
  const clear = Math.max(2, Math.round(step * 0.9))
  const show = keys.map((_, i) => i % step === 0)
  if (cross) {
    for (const bi of breaks.idx) {
      for (let j = Math.max(0, bi - clear); j <= Math.min(keys.length - 1, bi + clear); j++) {
        show[j] = false
      }
      show[bi] = true
    }
  }
  return {
    ...AXIS_TEXT,
    lineHeight: 11,
    interval: (i: number) => show[i] ?? false,
    formatter: (v: string) =>
      cross && breaks.keys.has(v) ? `${v.slice(0, 5)}\n${v.slice(6)}` : v.slice(6),
  }
})

const axisBottom = computed(() => (p.value.crossDay ? 28 : 18))

const bandPct = (key: string) => p.value.bands.find((b) => b.key === key)?.pct ?? 0
const bandText = (key: string) => {
  const b = p.value.bands.find((x) => x.key === key)
  if (!b) return '—'
  const m = Math.round(b.seconds / 60)
  return m >= 60 ? `${Math.floor(m / 60)} 小时 ${m % 60} 分` : `${m} 分`
}

const busiestHour = computed(() => {
  const list = [...p.value.eventHours].sort((a, b) => b.total - a.total)
  return list[0]?.label ?? '—'
})

/* ---------------- 1. 累计交付 ---------------- */
const cumulativeOption = computed(() => ({
  animation: !window.matchMedia('(prefers-reduced-motion: reduce)').matches,
  grid: { left: 34, right: 16, top: 10, bottom: axisBottom.value },
  tooltip: {
    ...TIP,
    trigger: 'axis',
    valueFormatter: (v: number) => `${v.toFixed(2)} kWh`,
  },
  xAxis: {
    type: 'category',
    data: p.value.labelKeys,
    boundaryGap: false,
    axisLine: { lineStyle: { color: '#e9edf1' } },
    axisTick: { show: false },
    axisLabel: axisLabel.value,
  },
  yAxis: {
    type: 'value',
    splitLine: { lineStyle: { color: '#eef1f4' } },
    axisLabel: AXIS_TEXT,
  },
  series: [
    {
      type: 'line',
      data: p.value.cumulative,
      showSymbol: false,
      lineStyle: { width: 1.8, color: '#0E5C57' },
      areaStyle: { color: 'rgba(14,92,87,.10)' },
    },
  ],
}))

/* ---------------- 2. 单周期交付 ---------------- */
const stepOption = computed(() => ({
  animation: false,
  grid: { left: 34, right: 16, top: 10, bottom: axisBottom.value },
  tooltip: {
    ...TIP,
    trigger: 'axis',
    valueFormatter: (v: number) => `${v.toFixed(2)} kWh`,
  },
  xAxis: {
    type: 'category',
    data: p.value.labelKeys,
    axisLine: { lineStyle: { color: '#e9edf1' } },
    axisTick: { show: false },
    axisLabel: axisLabel.value,
  },
  yAxis: {
    type: 'value',
    splitLine: { lineStyle: { color: '#eef1f4' } },
    axisLabel: AXIS_TEXT,
  },
  series: [
    {
      type: 'bar',
      data: p.value.perStep,
      itemStyle: { color: '#0E5C57', opacity: 0.62 },
      emphasis: { itemStyle: { opacity: 1 } },
      barCategoryGap: '18%',
      barMaxWidth: 14,
    },
  ],
}))

/* ---------------- 3. 状态环形 ---------------- */
const donutOption = computed(() => ({
  animation: false,
  tooltip: { ...TIP, trigger: 'item', valueFormatter: (v: number) => `${v} 个会话` },
  title: {
    text: String(p.value.stateTotal),
    subtext: '在场会话',
    left: 'center',
    top: '35%',
    textStyle: { fontSize: 20, fontWeight: 600, color: '#12181f', fontFamily: NUM },
    subtextStyle: { fontSize: 9.5, color: '#94a3b8' },
  },
  series: [
    {
      type: 'pie',
      radius: ['58%', '84%'],
      center: ['50%', '50%'],
      avoidLabelOverlap: true,
      label: { show: false },
      labelLine: { show: false },
      itemStyle: { borderColor: '#fff', borderWidth: 2 },
      data: p.value.states.map((s) => ({
        name: s.label,
        value: s.n,
        itemStyle: { color: s.color },
      })),
    },
  ],
}))

/* ---------------- 4. 缺电 Top5 ---------------- */
const unmetOption = computed(() => {
  const rows = [...p.value.unmetTop].reverse()
  return {
    animation: false,
    grid: { left: 46, right: 44, top: 6, bottom: 6 },
    tooltip: { ...TIP, trigger: 'item', valueFormatter: (v: number) => `${v.toFixed(2)} kWh` },
    xAxis: { type: 'value', show: false },
    yAxis: {
      type: 'category',
      data: rows.map((r) => r.short),
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { ...AXIS_TEXT, fontSize: 10, color: '#4a5563' },
    },
    series: [
      {
        type: 'bar',
        data: rows.map((r) => +r.kwh.toFixed(2)),
        barWidth: 9,
        itemStyle: { color: '#D97706', borderRadius: [0, 3, 3, 0] },
        label: {
          show: true,
          position: 'right',
          fontSize: 9.5,
          color: '#12181f',
          fontFamily: NUM,
          formatter: ({ value }: { value: number }) => `${value.toFixed(1)}`,
        },
      },
    ],
  }
})

/* ---------------- 6. 事件密度 ---------------- */
const TONE_COLOR: Record<string, string> = {
  ok: '#16A34A',
  info: '#2563EB',
  warn: '#D97706',
  danger: '#DC2626',
  muted: '#94A3B8',
}

const densityOption = computed(() => ({
  animation: false,
  grid: { left: 26, right: 8, top: 10, bottom: 22 },
  tooltip: { ...TIP, trigger: 'axis', axisPointer: { type: 'shadow' } },
  xAxis: {
    type: 'category',
    data: p.value.eventHours.map((h) => h.label.slice(6)),
    axisLine: { lineStyle: { color: '#e9edf1' } },
    axisTick: { show: false },
    axisLabel: { ...AXIS_TEXT, interval: 0, rotate: p.value.eventHours.length > 6 ? 30 : 0 },
  },
  yAxis: {
    type: 'value',
    minInterval: 1,
    splitLine: { lineStyle: { color: '#eef1f4' } },
    axisLabel: AXIS_TEXT,
  },
  series: p.value.eventTypes.map((t) => ({
    name: t.label,
    type: 'bar',
    stack: 'ev',
    barWidth: '52%',
    barMaxWidth: 26,
    itemStyle: { color: TONE_COLOR[t.tone] ?? '#94A3B8' },
    data: p.value.eventHours.map((h) => h.counts[t.label] ?? 0),
  })),
}))
</script>

<template>
  <section class="card profile">
    <div class="ph">
      <h2>运行画像</h2>
      <span class="meta">6 个视角 · 全部来自当前运行的执行点与事件</span>
    </div>

    <div class="cards">
      <!-- 1 累计交付 -->
      <article class="mini">
        <div class="chd">
          <h3>累计交付</h3>
          <span class="tip" title="Σ 站点功率 × 相邻采样间隔 ÷ 3600，基于当前 run 的执行点">i</span>
        </div>
        <div class="cv">
          <EChart v-if="p.hasSeries" :option="cumulativeOption" :height="132" />
          <p v-else class="empty">开始运行后出现</p>
        </div>
        <p class="cfoot">
          <b class="mono">{{ p.totalKwh.toFixed(2) }}</b> kWh 已充入 · 覆盖 {{ duration }}
        </p>
      </article>

      <!-- 2 单周期交付 -->
      <article class="mini">
        <div class="chd">
          <h3>单周期交付</h3>
          <span class="tip" title="同一口径的逐周期差分：一根柱 = 一个控制周期（300 仿真秒）">i</span>
        </div>
        <div class="cv">
          <EChart v-if="p.hasSeries" :option="stepOption" :height="132" />
          <p v-else class="empty">开始运行后出现</p>
        </div>
        <p class="cfoot">
          峰值周期 <b class="mono">{{ p.peakKwh.toFixed(2) }}</b> kWh · 中位
          <b class="mono">{{ medianKwh.toFixed(2) }}</b> kWh
        </p>
      </article>

      <!-- 3 状态环形 -->
      <article class="mini">
        <div class="chd">
          <h3>车辆状态</h3>
          <span
            class="tip"
            title="快照 state 经执行回执校正：有功率即充电中，与站级页同一口径；是当前时刻切片，不代表本场累计"
            >i</span
          >
        </div>
        <div class="cv">
          <EChart v-if="p.hasVehicles" :option="donutOption" :height="132" />
          <p v-else class="empty">开始运行后出现</p>
        </div>
        <div class="clegend">
          <span v-for="s in p.states" :key="s.key">
            <i :style="{ background: s.color }" aria-hidden="true"></i>{{ s.label }}
            <b class="mono">{{ s.n }}</b>
          </span>
        </div>
      </article>

      <!-- 4 缺电 Top5 -->
      <article class="mini">
        <div class="chd">
          <h3>单车缺电 Top5</h3>
          <span class="scope" title="逐台缺口只能取 /state 的在场会话；已离场会话的明细后端未提供，故标注口径">仅在场</span>
          <span
            class="tip"
            title="max(0, 目标 − 已交付)，逐台取在场会话。全场已结算口径的总缺口与 P90 见卡片底部（来自 /metrics）"
            >i</span
          >
        </div>
        <div class="cv">
          <EChart v-if="p.unmetTop.length" :option="unmetOption" :height="132" />
          <p v-else-if="p.unmetScope.hasSettled" class="empty">
            已结算 {{ p.unmetScope.closed }} 场，逐台明细不在接口里
          </p>
          <p v-else-if="p.hasVehicles" class="empty">在场会话均无缺口</p>
          <p v-else class="empty">开始运行后出现</p>
        </div>
        <p class="cfoot">
          <template v-if="p.unmetScope.hasSettled">
            全场已结算 <b class="mono">{{ p.unmetScope.closed }}</b> 场 · 总缺口
            <b class="mono">{{ (p.unmetScope.totalUnmet ?? 0).toFixed(2) }}</b> kWh<template
              v-if="p.unmetScope.p90Unmet != null"
            >
              · P90 <b class="mono">{{ p.unmetScope.p90Unmet.toFixed(1) }}</b></template
            >
          </template>
          <template v-else-if="p.unmetTop.length">
            在场前 5 名合计 <b class="mono">{{ unmetTotal.toFixed(2) }}</b> kWh · 柱长为 kWh
          </template>
          <template v-else> 柱长为 kWh · 口径为在场会话 </template>
        </p>
      </article>

      <!-- 5 负荷分档 -->
      <article class="mini">
        <div class="chd">
          <h3>负荷分档时长</h3>
          <span class="tip" title="按 站点功率 ÷ 站容量 给每个采样分档，统计各档累计时长占比">i</span>
        </div>
        <div class="cv bands">
          <template v-if="p.hasSeries">
            <div class="strip" role="img" aria-label="负荷分档时长占比">
              <i
                v-for="b in p.bands.filter((x) => x.pct > 0)"
                :key="b.key"
                :style="{ width: `${b.pct}%`, background: b.color }"
                :title="`${b.label} · ${b.pct.toFixed(1)}%`"
              ></i>
            </div>
            <ul class="brows">
              <li v-for="b in p.bands" :key="b.key">
                <i :style="{ background: b.color }" aria-hidden="true"></i>
                <span class="bl">{{ b.label }}</span>
                <b class="mono">{{ b.pct.toFixed(1) }}%</b>
                <span class="bt mono">{{ bandText(b.key) }}</span>
              </li>
            </ul>
          </template>
          <p v-else class="empty">开始运行后出现</p>
        </div>
        <p class="cfoot">
          容量 {{ fmtKw(capacity) }} kW · 贴 95% 以上占
          <b class="mono">{{ bandPct('high').toFixed(1) }}%</b>
        </p>
      </article>

      <!-- 6 事件密度 -->
      <article class="mini">
        <div class="chd">
          <h3>事件密度</h3>
          <span class="tip" title="按仿真小时聚合；含计划裁剪/拒绝/超时与降级，不含巡检通过的回执">i</span>
        </div>
        <div class="cv">
          <EChart v-if="p.hasEvents" :option="densityOption" :height="132" />
          <p v-else class="empty">开始运行后出现</p>
        </div>
        <div class="clegend">
          <span v-for="t in p.eventTypes.slice(0, 4)" :key="t.label">
            <i :style="{ background: TONE_COLOR[t.tone] }" aria-hidden="true"></i>{{ t.label }}
          </span>
          <span v-if="!p.eventTypes.length" class="quiet">本场尚无异常记录</span>
        </div>
      </article>
    </div>
  </section>
</template>

<style scoped>
.profile {
  padding-bottom: 4px;
}

.ph {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 16px 10px;
  border-bottom: 1px solid var(--grid-line);
}

.ph h2 {
  font-size: var(--fs-title);
  font-weight: 650;
}

.cards {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 1px;
  background: var(--grid-line);
}

.mini {
  background: var(--surface);
  padding: 11px 14px 10px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.chd {
  display: flex;
  align-items: center;
  gap: 6px;
}

.chd h3 {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--ink);
}

.tip {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 13px;
  height: 13px;
  border-radius: 50%;
  border: 1px solid #cdd6df;
  color: #8b98a6;
  font-size: 8.5px;
  font-style: italic;
  font-family: var(--font-num);
  cursor: help;
  line-height: 1;
  flex: none;
}

/* 口径标签：提醒这张榜不是全场口径，别当成总缺口 */
.scope {
  font-size: 9px;
  line-height: 1;
  padding: 2px 5px;
  border-radius: 3px;
  color: #8a5a12;
  background: #fdf4e3;
  border: 1px solid #f2e2c4;
  cursor: help;
  flex: none;
}

.cv {
  min-height: 132px;
  display: flex;
  align-items: center;
  justify-content: center;
}

.empty {
  font-size: 11px;
  color: #b3bcc7;
  padding: 34px 0;
}

.cfoot {
  font-size: 10.5px;
  color: var(--muted);
  border-top: 1px dashed #eff2f5;
  padding-top: 5px;
  line-height: 1.55;
}

.cfoot b {
  color: var(--ink);
  font-weight: 600;
}

.clegend {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 12px;
  font-size: 10.5px;
  color: var(--ink-2);
  border-top: 1px dashed #eff2f5;
  padding-top: 6px;
  min-height: 24px;
  align-items: center;
}

.clegend span {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.clegend i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
}

.clegend b {
  font-weight: 600;
  color: var(--ink);
}

.clegend .quiet {
  color: var(--muted);
}

/* 5 负荷分档 */
.bands {
  flex-direction: column;
  align-items: stretch;
  justify-content: center;
  gap: 8px;
}

.strip {
  display: flex;
  height: 12px;
  border-radius: 3px;
  overflow: hidden;
  background: #f1f4f6;
}

.strip i {
  display: block;
  height: 100%;
}

.brows {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.brows li {
  display: grid;
  grid-template-columns: 7px 46px 42px auto;
  align-items: center;
  gap: 6px;
  font-size: 10px;
  color: var(--ink-2);
}

.brows i {
  width: 6px;
  height: 6px;
  border-radius: 2px;
}

.brows .bl {
  font-family: var(--font-num);
  color: var(--muted);
}

.brows b {
  font-weight: 600;
  color: var(--ink);
  text-align: right;
}

.brows .bt {
  color: var(--muted);
  font-size: 9.5px;
  text-align: left;
}

@media (max-width: 1240px) {
  .cards {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 900px) {
  .cards {
    grid-template-columns: 1fr;
  }
}
</style>
