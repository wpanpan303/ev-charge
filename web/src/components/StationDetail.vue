<script setup lang="ts">
import { computed } from 'vue'
import type { Vehicle, VehicleState } from '@/api/types'
import { fmtKw, fmtKwh, fmtPctDown, sessionShort, shortTime } from '@/utils/format'
import { effectiveState, slotLabel } from '@/utils/slots'

const props = defineProps<{
  slot: number | null
  vehicle: Vehicle | null
  power: number
}>()

const META: Record<VehicleState, { label: string; tone: string }> = {
  CHARGING: { label: '充电中', tone: 'ok' },
  WAITING: { label: '等待申报', tone: 'muted' },
  QUEUED: { label: '等待充电', tone: 'info' },
  TARGET_MET: { label: '目标已达', tone: 'muted' },
}

const pct = computed(() => {
  if (!props.vehicle || props.vehicle.target_energy_kwh <= 0) return 0
  return Math.min(100, (props.vehicle.delivered_energy_kwh / props.vehicle.target_energy_kwh) * 100)
})

const meta = computed(() =>
  props.vehicle ? META[effectiveState(props.vehicle, props.power)] : null,
)

const remain = computed(() => {
  if (!props.vehicle) return 0
  return Math.max(0, props.vehicle.target_energy_kwh - props.vehicle.delivered_energy_kwh)
})
</script>

<template>
  <div class="detail card">
    <div class="hd">
      <div>
        <p class="field-label">车位</p>
        <p class="slot mono">{{ slot ? slotLabel(slot) : '—' }}</p>
      </div>
      <span v-if="meta" class="tag" :class="meta.tone">{{ meta.label }}</span>
    </div>

    <template v-if="vehicle">
      <dl class="rows">
        <div class="row">
          <dt>会话短号</dt>
          <dd class="mono">{{ sessionShort(vehicle.session_id) }}</dd>
        </div>
        <div class="row">
          <dt>实际功率</dt>
          <dd class="mono strong">{{ fmtKw(power) }} <i>kW</i></dd>
        </div>
        <div class="row">
          <dt>申报上限</dt>
          <dd class="mono">{{ fmtKw(vehicle.max_power_kw) }} <i>kW</i></dd>
        </div>
        <div class="row">
          <dt>已交付</dt>
          <dd class="mono">{{ fmtKwh(vehicle.delivered_energy_kwh) }} <i>kWh</i></dd>
        </div>
        <div class="row">
          <dt>目标电量</dt>
          <dd class="mono">{{ fmtKwh(vehicle.target_energy_kwh) }} <i>kWh</i></dd>
        </div>
        <div class="row">
          <dt>剩余缺口</dt>
          <dd class="mono">{{ fmtKwh(remain) }} <i>kWh</i></dd>
        </div>
        <div class="row">
          <dt>申报离站</dt>
          <dd class="mono">{{ shortTime(vehicle.requested_departure_utc) }}</dd>
        </div>
        <div class="row">
          <dt>接入时刻</dt>
          <dd class="mono">{{ shortTime(vehicle.connection_time_utc) }}</dd>
        </div>
      </dl>

      <div class="prog">
        <div class="prog-hd">
          <span class="field-label">完成进度</span>
          <span class="mono pct">{{ fmtPctDown(pct) }}%</span>
        </div>
        <div class="track"><i :style="{ width: `${Math.max(pct, 1)}%` }"></i></div>
      </div>

      <p class="sid mono" :title="vehicle.session_id">{{ vehicle.session_id }}</p>
      <p class="site">站点 {{ vehicle.station_id }}</p>
    </template>

    <div v-else class="idle">
      <p class="idle-t">{{ slot ? '该车位空闲' : '未选择车位' }}</p>
      <p class="idle-h">
        {{ slot ? '没有车辆接入。点击其他车位查看详情。' : '点击左侧任意车位查看会话详情。' }}
      </p>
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
  padding-bottom: 10px;
  border-bottom: 1px solid var(--grid-line);
}

.slot {
  font-size: 22px;
  font-weight: 600;
  letter-spacing: 0.01em;
  line-height: 1.3;
}

.rows {
  margin: 10px 0 0;
  display: flex;
  flex-direction: column;
}

.row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  padding: 5.5px 0;
  border-bottom: 1px dashed #eff2f5;
}

.row:last-child {
  border-bottom: none;
}

dt {
  font-size: 11.5px;
  color: var(--muted);
  white-space: nowrap;
}

dd {
  margin: 0;
  font-size: 12.5px;
  color: var(--ink);
  text-align: right;
}

dd.strong {
  font-weight: 600;
  font-size: 13.5px;
}

dd i {
  font-style: normal;
  font-size: 9.5px;
  color: var(--muted);
}

.prog {
  margin-top: 12px;
}

.prog-hd {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  margin-bottom: 5px;
}

.pct {
  font-size: 12px;
  color: var(--ink);
}

.track {
  height: 5px;
  background: #eef1f4;
  border-radius: 3px;
  overflow: hidden;
}

.track i {
  display: block;
  height: 100%;
  background: var(--brand);
  border-radius: 3px;
  transition: width 0.4s var(--ease);
}

.sid {
  margin-top: 12px;
  font-size: 9.5px;
  color: #a8b1bc;
  word-break: break-all;
  line-height: 1.5;
}

.site {
  font-size: 10.5px;
  color: var(--muted);
  margin-top: 2px;
}

.idle {
  margin: auto 0;
  padding: 28px 4px;
  text-align: center;
}

.idle-t {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--ink-2);
}

.idle-h {
  font-size: 11.5px;
  color: var(--muted);
  margin-top: 3px;
  line-height: 1.6;
}
</style>
