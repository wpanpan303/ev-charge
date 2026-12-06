<script setup lang="ts">
import { computed } from 'vue'
import { fmtKw, fmtKwh, fmtPct } from '@/utils/format'

const props = withDefaults(
  defineProps<{
    power: number | null
    capacity: number
    charging: number
    vehicles: number
    satisfaction: number | null
    unmet: number | null
    switching?: boolean
    loading?: boolean
  }>(),
  { switching: false, loading: false },
)

const loadPct = computed(() => {
  if (props.power == null || !props.capacity) return 0
  return Math.min(100, (props.power / props.capacity) * 100)
})

const loadTone = computed(() => {
  if (loadPct.value >= 95) return 'danger'
  if (loadPct.value >= 80) return 'warn'
  return 'ok'
})

const cards = computed(() => [
  {
    id: 'load',
    label: '站点负荷',
    value: props.power == null ? '—' : fmtKw(props.power),
    unit: 'kW',
    foot: `容量 ${fmtKw(props.capacity)} kW · 负载率 ${fmtPct(loadPct.value)}%`,
    tone: loadTone.value,
    meter: loadPct.value,
    note: props.switching ? '计划切换中，显示上次读数' : '',
  },
  {
    id: 'charge',
    label: '在充车辆',
    value: String(props.charging),
    unit: '辆',
    foot: `在场 ${props.vehicles} 个会话 · 20 个车位`,
    tone: 'info',
    meter: (props.vehicles / 20) * 100,
    note: '',
  },
  {
    id: 'sat',
    label: '满意度',
    value: props.satisfaction == null ? '—' : fmtPct(props.satisfaction),
    unit: '%',
    foot: props.satisfaction == null ? '尚无会话离场 · 结算后统计' : '已离场会话 · 交付/目标',
    tone: 'ok',
    meter: props.satisfaction ?? 0,
    note: '',
  },
  {
    id: 'unmet',
    label: '未达成电量',
    value: props.unmet == null ? '—' : fmtKwh(props.unmet),
    unit: 'kWh',
    foot: props.unmet == null ? '尚无会话离场 · 结算后统计' : '已离场会话累计缺口',
    tone: props.unmet && props.unmet > 0 ? 'warn' : 'ok',
    meter: null as number | null,
    note: '',
  },
])
</script>

<template>
  <div class="grid-4 kpis">
    <article v-for="c in cards" :key="c.id" class="kpi card" :class="c.tone">
      <p class="field-label lbl">{{ c.label }}</p>
      <p class="val">
        <span class="num">{{ loading && c.value === '—' ? '··' : c.value }}</span>
        <small>{{ c.unit }}</small>
      </p>
      <div v-if="c.meter !== null" class="meter" :class="c.tone" aria-hidden="true">
        <span :style="{ width: `${Math.max(c.meter, 1.5)}%` }"></span>
      </div>
      <p class="foot">{{ c.foot }}</p>
      <p v-if="c.note" class="note">{{ c.note }}</p>
    </article>
  </div>
</template>

<style scoped>
.kpi {
  padding: 14px 16px 13px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  position: relative;
  overflow: hidden;
}

.lbl {
  font-size: 10px;
  letter-spacing: 0.12em;
}

.val {
  display: flex;
  align-items: baseline;
  gap: 6px;
  margin-top: 4px;
  line-height: 1.15;
}

.val .num {
  font-size: var(--fs-metric);
  font-weight: 600;
  letter-spacing: -0.02em;
  color: var(--ink);
}

.val small {
  font-size: 11px;
  color: var(--muted);
  font-weight: 500;
}

.meter {
  height: 3px;
  border-radius: 3px;
  background: #eef1f4;
  margin: 9px 0 7px;
  overflow: hidden;
}

.meter span {
  display: block;
  height: 100%;
  border-radius: 3px;
  transition: width 0.5s var(--ease);
}

.meter.ok span {
  background: var(--ok);
}
.meter.warn span {
  background: var(--warn);
}
.meter.danger span {
  background: var(--danger);
}
.meter.info span {
  background: var(--info);
}

.foot {
  font-size: 11px;
  color: var(--ink-2);
  line-height: 1.5;
}

.note {
  font-size: 10.5px;
  color: var(--warn);
}

.kpi.warn::after,
.kpi.danger::after {
  content: '';
  position: absolute;
  inset: 0 auto 0 0;
  width: 2px;
  background: currentColor;
  opacity: 0;
}

.kpi.warn::after {
  background: var(--warn);
  opacity: 1;
}
.kpi.danger::after {
  background: var(--danger);
  opacity: 1;
}
</style>
