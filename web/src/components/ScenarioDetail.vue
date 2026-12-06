<script setup lang="ts">
/** 场景车辆详情：字段比回放页少（没有申报/接入时刻），只看这次仿真里能验证的东西 */
import { computed } from 'vue'
import { STATUS_META, statusOf, type ScenarioVehicle } from '@/utils/scenario'
import { fmtKw, fmtKwh, fmtPctDown } from '@/utils/format'

const props = defineProps<{
  vehicle: ScenarioVehicle | null
  /** 仿真当前时刻 */
  now: number
}>()

const emit = defineEmits<{ leave: [name: string] }>()

const status = computed(() => (props.vehicle ? statusOf(props.vehicle, props.now) : null))
const meta = computed(() => (status.value ? STATUS_META[status.value] : null))

const pct = computed(() => {
  const v = props.vehicle
  if (!v || v.target <= 0) return 0
  return Math.max(0, Math.min(100, (v.delivered / v.target) * 100))
})

const bayLabel = computed(() =>
  props.vehicle?.bay == null ? '—' : `P${String(props.vehicle.bay + 1).padStart(2, '0')}`,
)

const canLeave = computed(
  () => !!props.vehicle && props.vehicle.arrival <= props.now && props.vehicle.leftAt == null,
)
</script>

<template>
  <div class="detail card">
    <div class="hd">
      <div>
        <p class="field-label">车位</p>
        <p class="slot mono">{{ bayLabel }}</p>
      </div>
      <span v-if="meta" class="tag" :class="meta.tone">{{ meta.label }}</span>
    </div>

    <template v-if="vehicle">
      <p class="name mono">{{ vehicle.name }}</p>

      <dl class="rows">
        <div class="row">
          <dt>实际功率</dt>
          <dd class="mono strong">{{ fmtKw(vehicle.power) }} <i>kW</i></dd>
        </div>
        <div class="row">
          <dt>功率上限</dt>
          <dd class="mono">{{ fmtKw(vehicle.limit) }} <i>kW</i></dd>
        </div>
        <div class="row">
          <dt>已交付</dt>
          <dd class="mono">{{ fmtKwh(vehicle.delivered) }} <i>kWh</i></dd>
        </div>
        <div class="row">
          <dt>目标电量</dt>
          <dd class="mono">{{ fmtKwh(vehicle.target) }} <i>kWh</i></dd>
        </div>
        <div class="row">
          <dt>剩余缺口</dt>
          <dd class="mono">{{ fmtKwh(Math.max(0, vehicle.target - vehicle.delivered)) }} <i>kWh</i></dd>
        </div>
      </dl>

      <div class="prog">
        <div class="prog-hd">
          <span class="field-label">完成进度</span>
          <span class="mono pct">{{ fmtPctDown(pct) }}%</span>
        </div>
        <div class="track"><i :style="{ width: `${Math.max(pct, 1)}%` }"></i></div>
      </div>

      <button class="btn sm leave" :disabled="!canLeave" @click="emit('leave', vehicle.name)">
        {{ canLeave ? '让这辆车提前离站' : vehicle.leftAt != null ? '已离站' : '尚未到达' }}
      </button>
      <p class="hint">离站后立即释放车位并重算其余车辆功率；已交付电量不会回退。</p>
    </template>

    <div v-else class="idle">
      <p class="idle-t">未选择车辆</p>
      <p class="idle-h">点 3D 场景里的车、2D 格子，或下方列表任一行查看这台车的读数。</p>
    </div>
  </div>
</template>

<style scoped>
.detail {
  padding: 14px 16px 16px;
  display: flex;
  flex-direction: column;
  height: 100%;
}

.hd {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--grid-line);
}

.slot {
  font-size: 22px;
  font-weight: 600;
  line-height: 1.25;
}

.name {
  margin-top: 9px;
  font-size: 12.5px;
  color: var(--ink);
  font-weight: 600;
  letter-spacing: 0.02em;
}

.rows {
  margin: 6px 0 0;
  display: flex;
  flex-direction: column;
}

.row {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  padding: 5px 0;
  border-bottom: 1px dashed #eff2f5;
}

.row dt {
  font-size: 11.5px;
  color: var(--muted);
}

.row dd {
  margin: 0;
  font-size: 12px;
  color: var(--ink);
  text-align: right;
}

.row dd i {
  font-style: normal;
  font-size: 9.5px;
  color: var(--muted);
}

.row dd.strong {
  font-weight: 600;
}

.prog {
  margin-top: 11px;
  margin-bottom: 16px;
}

.prog-hd {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
}

.prog .pct {
  font-size: 12px;
  color: var(--ink);
}

.track {
  margin-top: 5px;
  height: 4px;
  border-radius: 3px;
  background: #eef1f4;
  overflow: hidden;
}

.track i {
  display: block;
  height: 100%;
  border-radius: 3px;
  background: var(--brand);
}

.leave {
  margin-top: auto;
  width: 100%;
}

.hint {
  margin-top: 8px;
  font-size: 10px;
  color: var(--muted);
  line-height: 1.55;
}

.idle {
  padding: 40px 0 34px;
  text-align: center;
}

.idle-t {
  font-size: 12.5px;
  color: var(--ink-2);
  font-weight: 600;
}

.idle-h {
  margin-top: 6px;
  font-size: 11px;
  color: var(--muted);
  line-height: 1.7;
}
</style>
