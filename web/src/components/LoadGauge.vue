<script setup lang="ts">
import { computed } from 'vue'
import { fmtKw } from '@/utils/format'

const props = withDefaults(
  defineProps<{
    power: number | null
    capacity: number
    charging: number
    vehicles: number
    switching?: boolean
    loading?: boolean
    phase?: string
  }>(),
  { switching: false, loading: false, phase: '' },
)

/* 几何：半圆 180°，cy 为圆心，r 为弧半径 */
const CX = 160
const CY = 168
const R = 118

const pct = computed(() => {
  if (props.power == null || !props.capacity) return 0
  return Math.max(0, Math.min(100, (props.power / props.capacity) * 100))
})

const zone = computed<'ok' | 'warn' | 'danger'>(() => {
  if (pct.value >= 95) return 'danger'
  if (pct.value >= 80) return 'warn'
  return 'ok'
})

const zoneColor = computed(
  () => ({ ok: 'var(--ok)', warn: 'var(--warn)', danger: 'var(--danger)' })[zone.value],
)

const headline = computed(() => {
  if (props.phase === 'finished') return { text: '运行已结束', tone: 'muted' as const }
  if (props.switching) return { text: '计划切换中', tone: 'warn' as const }
  if (props.power == null) return { text: '无实时读数', tone: 'muted' as const }
  if (pct.value >= 95) return { text: '接近满载', tone: 'danger' as const }
  if (pct.value >= 80) return { text: '负荷偏高', tone: 'warn' as const }
  return { text: '运行正常', tone: 'ok' as const }
})

function polar(deg: number, r: number) {
  const a = (deg * Math.PI) / 180
  return [CX + r * Math.cos(a), CY - r * Math.sin(a)] as const
}

/** 角度随比例递减：0% → 180°，100% → 0° */
function arcPath(fromPct: number, toPct: number) {
  const a1 = 180 - 1.8 * fromPct
  const a2 = 180 - 1.8 * toPct
  const [x1, y1] = polar(a1, R)
  const [x2, y2] = polar(a2, R)
  const large = Math.abs(a1 - a2) > 180 ? 1 : 0
  return `M${x1.toFixed(2)} ${y1.toFixed(2)} A${R} ${R} 0 ${large} 1 ${x2.toFixed(2)} ${y2.toFixed(2)}`
}

const bands = [
  { from: 0, to: 80, color: 'var(--ok)', label: '正常' },
  { from: 80, to: 95, color: 'var(--warn)', label: '偏高' },
  { from: 95, to: 100, color: 'var(--danger)', label: '满载' },
].map((b) => ({ ...b, d: arcPath(b.from, b.to) }))

/** 指针式读数：短径向刻度压在弧上，不遮挡中心数字 */
const marker = computed(() => {
  const a = 180 - 1.8 * Math.max(pct.value, 0.4)
  const [x1, y1] = polar(a, R - 13)
  const [x2, y2] = polar(a, R + 9)
  const [cx, cy] = polar(a, R - 13)
  return { x1, y1, x2, y2, cx, cy }
})

const ticks = computed(() =>
  [0, 25, 50, 75, 100].map((t) => {
    const a = 180 - 1.8 * t
    const [x1, y1] = polar(a, R - 13)
    const [x2, y2] = polar(a, R - 20)
    const [lx, ly] = polar(a, R - 34)
    return {
      t,
      x1,
      y1,
      x2,
      y2,
      lx,
      ly,
      inner: t > 0 && t < 100,
      text: fmtKw((props.capacity * t) / 100),
    }
  }),
)

/** 0 kW 时画一段最小可见弧，避免看起来像坏掉 */
const showStub = computed(() => pct.value < 0.6)
const valueArc = computed(() => (pct.value > 0.6 ? arcPath(0, pct.value) : ''))
</script>

<template>
  <div class="gauge">
    <div class="head">
      <h2>站点负荷</h2>
      <span class="state" :class="headline.tone">
        <i class="dot" aria-hidden="true"></i>{{ headline.text }}
      </span>
    </div>

    <svg viewBox="0 0 320 202" class="dial" role="img" :aria-label="`当前负荷 ${fmtKw(power)} 千瓦，容量 ${fmtKw(capacity)} 千瓦`">
      <path :d="arcPath(0, 100)" fill="none" stroke="#EDF0F3" stroke-width="15" stroke-linecap="butt" />
      <path
        v-for="b in bands"
        :key="b.from"
        :d="b.d"
        fill="none"
        :stroke="b.color"
        stroke-width="15"
        stroke-linecap="butt"
        opacity="0.2"
      />
      <path
        v-if="valueArc"
        :d="valueArc"
        fill="none"
        :stroke="zoneColor"
        stroke-width="15"
        stroke-linecap="round"
      />
      <path
        v-if="showStub"
        :d="arcPath(0, 2.6)"
        fill="none"
        stroke="#AEB9C5"
        stroke-width="15"
        stroke-linecap="round"
      />
      <circle
        v-if="showStub"
        :cx="polar(180, R)[0] + 3"
        :cy="polar(180, R)[1]"
        r="4"
        fill="#8E9AA8"
      />

      <!-- 刻度与容量刻度值 -->
      <g>
        <line
          v-for="t in ticks"
          :key="t.t"
          :x1="t.x1"
          :y1="t.y1"
          :x2="t.x2"
          :y2="t.y2"
          stroke="#C9D2DB"
          stroke-width="1"
        />
        <text
          v-for="t in ticks.filter((x) => x.inner)"
          :key="`l${t.t}`"
          :x="t.lx"
          :y="t.ly + 3"
          text-anchor="middle"
          class="tick-txt"
          font-size="8.5"
          fill="#A8B1BC"
        >
          {{ t.text }}
        </text>
        <text
          :x="CX - R"
          :y="CY + 19"
          text-anchor="middle"
          class="tick-txt"
          font-size="8.5"
          fill="#A8B1BC"
        >0</text>
        <text
          :x="CX + R"
          :y="CY + 19"
          text-anchor="middle"
          class="tick-txt"
          font-size="8.5"
          fill="#A8B1BC"
        >{{ fmtKw(capacity) }}</text>
      </g>

      <!-- 80% / 95% 阈值线 -->
      <g>
        <line
          v-for="th in [80, 95]"
          :key="th"
          :x1="polar(180 - 1.8 * th, R - 12)[0]"
          :y1="polar(180 - 1.8 * th, R - 12)[1]"
          :x2="polar(180 - 1.8 * th, R + 12)[0]"
          :y2="polar(180 - 1.8 * th, R + 12)[1]"
          :stroke="th === 80 ? 'var(--warn)' : 'var(--danger)'"
          stroke-width="1.4"
          stroke-dasharray="2 2"
          opacity="0.65"
        />
      </g>

      <!-- 读数标记 -->
      <g v-if="power != null">
        <line
          :x1="marker.x1"
          :y1="marker.y1"
          :x2="marker.x2"
          :y2="marker.y2"
          :stroke="zoneColor"
          stroke-width="2.6"
          stroke-linecap="round"
        />
        <circle :cx="marker.x2" :cy="marker.y2" r="3" :fill="zoneColor" />
      </g>

      <text x="160" y="124" text-anchor="middle" class="reading">
        {{ loading && power == null ? '··' : fmtKw(power) }}
      </text>
      <text x="160" y="141" text-anchor="middle" font-size="10" fill="#8792A0">kW 当前功率</text>
      <text x="160" y="163" text-anchor="middle" font-size="10.5" fill="#4A5563">
        容量 {{ fmtKw(capacity) }} kW · 在充 {{ charging }} 辆
      </text>
    </svg>

    <div class="legend" aria-label="负荷区间图例">
      <span v-for="b in bands" :key="b.label" class="lg">
        <i :style="{ background: b.color }" aria-hidden="true"></i>
        {{ b.label }} {{ b.from }}–{{ b.to }}%
      </span>
    </div>
  </div>
</template>

<style scoped>
.gauge {
  padding: 14px 16px 12px;
  display: flex;
  flex-direction: column;
  height: 100%;
}

.head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.head h2 {
  font-size: var(--fs-title);
  font-weight: 650;
}

.state {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 11.5px;
  font-weight: 600;
}

.state .dot {
  width: 6px;
  height: 6px;
  background: currentColor;
}
.state.ok {
  color: #14803c;
}
.state.warn {
  color: #a55c05;
}
.state.danger {
  color: #b91c1c;
}
.state.muted {
  color: var(--muted);
}

.dial {
  width: 100%;
  max-width: 360px;
  margin: 2px auto 0;
  display: block;
}

.tick-txt {
  font-family: var(--font-num);
  font-variant-numeric: tabular-nums;
}

.reading {
  font-family: var(--font-num);
  font-size: 40px;
  font-weight: 600;
  letter-spacing: -0.03em;
  fill: var(--ink);
  font-variant-numeric: tabular-nums;
}

.legend {
  display: flex;
  justify-content: center;
  gap: 14px;
  flex-wrap: wrap;
  margin-top: auto;
  padding-top: 6px;
  border-top: 1px solid var(--grid-line);
}

.lg {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 10.5px;
  color: var(--ink-2);
}

.lg i {
  width: 12px;
  height: 4px;
  border-radius: 2px;
  display: block;
}
</style>
