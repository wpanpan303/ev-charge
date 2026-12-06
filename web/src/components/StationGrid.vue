<script setup lang="ts">
/** 2D 车位网格：3D 的等价视图，信息与交互完全相同，只是换成格子 */
import { computed } from 'vue'
import type { BayCell } from '@/utils/bays'
import { fmtKw, fmtPctDown } from '@/utils/format'

const props = withDefaults(
  defineProps<{
    cells: BayCell[]
    selected: number | null
    onlyCharging?: boolean
  }>(),
  { onlyCharging: false },
)

const emit = defineEmits<{ select: [bay: number] }>()

const STATE_LABEL: Record<string, string> = {
  CHARGING: '充电中',
  QUEUED: '等待充电',
  WAITING: '等待申报',
  TARGET_MET: '目标已达',
}

const STATE_COLOR: Record<string, string> = {
  CHARGING: 'var(--ok)',
  QUEUED: 'var(--info)',
  WAITING: 'var(--muted)',
  TARGET_MET: '#5B6675',
}

const shown = computed(() =>
  // 只看在充：保留车位位置，不重排，避免 P01 变成另一辆车
  props.onlyCharging ? props.cells.filter((c) => c.state === 'CHARGING') : props.cells,
)
</script>

<template>
  <div class="grid" role="list" aria-label="20 个车位">
    <button
      v-for="c in shown"
      :key="c.bay"
      class="cell"
      :class="{
        filled: !!c.id,
        charging: c.state === 'CHARGING',
        selected: selected === c.bay,
        met: c.state === 'TARGET_MET',
      }"
      role="listitem"
      :aria-pressed="selected === c.bay"
      :aria-label="`${c.label}${c.id ? ` · 已占用 · ${STATE_LABEL[c.state ?? '']}` : ' · 空闲'}`"
      :style="{ gridColumn: ((c.bay - 1) % 5) + 1, gridRow: Math.floor((c.bay - 1) / 5) + 1 }"
      @click="emit('select', c.bay)"
    >
      <span class="top">
        <span class="slot mono">{{ c.label }}</span>
        <span
          v-if="c.state"
          class="dot"
          :style="{ background: STATE_COLOR[c.state] }"
          aria-hidden="true"
        ></span>
      </span>

      <template v-if="c.id">
        <span class="pwr">
          <b class="mono">{{ fmtKw(c.power) }}</b><i>kW</i>
        </span>
        <span class="bar" aria-hidden="true"><i :style="{ width: `${Math.max(c.pct, 2)}%` }"></i></span>
        <span class="st">{{ STATE_LABEL[c.state ?? ''] }} · {{ fmtPctDown(c.pct) }}%</span>
      </template>
      <template v-else>
        <span class="pwr idle">空闲</span>
        <span class="st">未接入车辆</span>
      </template>
    </button>
  </div>
</template>

<style scoped>
.grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 9px;
}

.cell {
  display: flex;
  flex-direction: column;
  gap: 5px;
  align-items: stretch;
  text-align: left;
  min-height: 92px;
  padding: 9px 10px 10px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--surface);
  cursor: pointer;
  transition: border-color 0.14s var(--ease), box-shadow 0.14s var(--ease);
}

.cell:hover {
  border-color: #c4ced8;
}

.cell.charging {
  background: #fbfefc;
}

.cell.selected {
  border-color: var(--brand);
  box-shadow: 0 0 0 2px rgba(14, 92, 87, 0.14);
}

.cell.met {
  background: #fafbfc;
}

.top {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.slot {
  font-size: 10.5px;
  letter-spacing: 0.08em;
  color: var(--muted);
}

.cell.filled .slot {
  color: var(--ink-2);
}

.dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
}

.pwr {
  display: flex;
  align-items: baseline;
  gap: 4px;
  color: var(--ink);
}

.pwr b {
  font-size: 19px;
  font-weight: 600;
  letter-spacing: -0.02em;
  line-height: 1.1;
}

.pwr i {
  font-style: normal;
  font-size: 9.5px;
  color: var(--muted);
}

.pwr.idle {
  font-size: 12px;
  color: #b3bcc7;
  line-height: 1.6;
}

.bar {
  height: 3px;
  background: #eef1f4;
  border-radius: 3px;
  overflow: hidden;
}

.bar i {
  display: block;
  height: 100%;
  background: var(--ink-2);
  border-radius: 3px;
}

.cell.charging .bar i {
  background: var(--ok);
}

.cell.met .bar i {
  background: #8a95a3;
}

.st {
  font-size: 10.5px;
  color: var(--muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

@media (max-width: 1440px) {
  .cell {
    min-height: 86px;
    padding: 8px 9px;
  }
  .pwr b {
    font-size: 17px;
  }
}
</style>
