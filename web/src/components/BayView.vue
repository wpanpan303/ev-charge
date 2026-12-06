<script setup lang="ts">
/**
 * 车位视图容器：3D 场景 / 2D 网格二选一，其余全共用。
 * 切换只换渲染层 —— cells、选中态、筛选都不动，所以两个视图永远说同一件事。
 */
import { computed, ref } from 'vue'
import Scene3D from './Scene3D.vue'
import StationGrid from './StationGrid.vue'
import type { BayCell } from '@/utils/bays'
import { fmtKw } from '@/utils/format'
import type { SceneModel } from '@/scene/scene'

const props = withDefaults(
  defineProps<{
    cells: BayCell[]
    selected: number | null
    model: SceneModel | null
    onlyCharging?: boolean
    /** 3D 画布高度 */
    height?: number
    /** 底部说明，由页面提供：回放页与场景页的车位来源不同 */
    note?: string
    /** 车位不足的提示（同期会话 > 20 时才传） */
    overflow?: string | null
  }>(),
  { onlyCharging: false, height: 420, note: '', overflow: null },
)

const emit = defineEmits<{ select: [bay: number] }>()

const mode = ref<'3d' | '2d'>('3d')
const fallback = ref(false)

const STATE_ORDER = ['CHARGING', 'QUEUED', 'WAITING', 'TARGET_MET'] as const
const META: Record<string, { label: string; color: string }> = {
  CHARGING: { label: '充电中', color: 'var(--ok)' },
  QUEUED: { label: '等待充电', color: 'var(--info)' },
  WAITING: { label: '等待申报', color: 'var(--muted)' },
  TARGET_MET: { label: '目标已达', color: '#5B6675' },
}

const counts = computed(() => {
  const c: Record<string, number> = {}
  for (const cell of props.cells) if (cell.state) c[cell.state] = (c[cell.state] ?? 0) + 1
  return c
})

const occupied = computed(() => props.cells.filter((c) => c.id).length)
const idle = computed(() => props.cells.length - occupied.value)
const totalPower = computed(() => props.cells.reduce((s, c) => s + c.power, 0))

function onUnavailable() {
  // 没有 2D 上下文：静默落到网格，不弹错误
  fallback.value = true
  mode.value = '2d'
}
</script>

<template>
  <div class="bayview">
    <div class="bar">
      <div class="legend">
        <span v-for="k in STATE_ORDER" :key="k" class="lg">
          <i :style="{ background: META[k].color }" aria-hidden="true"></i>
          {{ META[k].label }}
          <b class="mono">{{ counts[k] ?? 0 }}</b>
        </span>
        <span class="lg"><i class="hollow" aria-hidden="true"></i>空闲 <b class="mono">{{ idle }}</b></span>
        <span class="lg total">
          占用 <b class="mono">{{ occupied }}</b>/{{ cells.length }}
          <template v-if="totalPower > 0"> · <b class="mono">{{ fmtKw(totalPower) }}</b> kW</template>
        </span>
      </div>

      <div class="modes" role="group" aria-label="视图切换">
        <button
          type="button"
          :aria-pressed="mode === '3d'"
          :disabled="fallback || !model"
          @click="mode = '3d'"
        >
          3D 场景
        </button>
        <button type="button" :aria-pressed="mode === '2d'" @click="mode = '2d'">2D 车位</button>
      </div>
    </div>

    <Scene3D
      v-if="mode === '3d'"
      :cells="cells"
      :selected="selected"
      :model="model"
      :height="height"
      :only-charging="onlyCharging"
      @select="emit('select', $event)"
      @unavailable="onUnavailable"
    />
    <StationGrid
      v-else
      :cells="cells"
      :selected="selected"
      :only-charging="onlyCharging"
      @select="emit('select', $event)"
    />

    <p v-if="fallback" class="fallback">
      当前为 2D 视图：这台机器的浏览器没有提供 Canvas 2D 上下文，信息与交互完全一致。
    </p>

    <p v-if="overflow" class="overflow">{{ overflow }}</p>
    <p v-if="note" class="note">{{ note }}</p>
  </div>
</template>

<style scoped>
.bayview {
  display: flex;
  flex-direction: column;
  gap: 11px;
}

.bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 8px 10px;
  background: #f8fafb;
  border: 1px solid var(--grid-line);
  border-radius: var(--radius-sm);
}

.legend {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px 13px;
}

.lg {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 11.5px;
  color: var(--ink-2);
}

.lg i {
  width: 7px;
  height: 7px;
  border-radius: 50%;
}

.lg i.hollow {
  border: 1px solid #c9d2db;
  background: transparent;
}

.lg b {
  font-weight: 600;
  color: var(--ink);
  font-size: 11px;
}

.lg.total {
  padding-left: 11px;
  border-left: 1px solid var(--border);
  color: var(--muted);
}

.lg.total b {
  color: var(--ink-2);
}

.modes {
  display: inline-flex;
  padding: 2px;
  background: #eef1f4;
  border-radius: 7px;
  gap: 2px;
}

.modes button {
  height: 24px;
  padding: 0 10px;
  border: none;
  border-radius: 5px;
  background: transparent;
  font-size: 11.5px;
  color: var(--ink-2);
  cursor: pointer;
}

.modes button[aria-pressed='true'] {
  background: var(--surface);
  color: var(--ink);
  font-weight: 600;
  box-shadow: var(--shadow-1);
}

.modes button:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.fallback {
  font-size: 10.5px;
  color: var(--muted);
  line-height: 1.6;
}

.overflow {
  font-size: 10.5px;
  color: #a55c05;
  background: var(--warn-bg);
  border: 1px solid #f3dfbe;
  border-radius: 8px;
  padding: 6px 10px;
  line-height: 1.6;
}

.note {
  font-size: 10.5px;
  color: var(--muted);
  line-height: 1.6;
}
</style>
