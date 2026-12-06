<script setup lang="ts">
import { computed, ref } from 'vue'
import type { Vehicle, VehicleState } from '@/api/types'
import { fmtKw, fmtKwh, fmtPctDown, sessionShort, shortTime } from '@/utils/format'
import { assignSlots, effectiveState, slotLabel } from '@/utils/slots'
import SeverityTag from './SeverityTag.vue'

const props = withDefaults(
  defineProps<{
    vehicles: Vehicle[]
    powerMap: Map<string, number>
    capacity: number
    showSlot?: boolean
  }>(),
  { showSlot: true },
)

const META: Record<VehicleState, { label: string; tone: 'ok' | 'info' | 'muted' }> = {
  CHARGING: { label: '充电中', tone: 'ok' },
  QUEUED: { label: '等待充电', tone: 'info' },
  WAITING: { label: '等待申报', tone: 'muted' },
  TARGET_MET: { label: '目标已达', tone: 'muted' },
}

const onlyPowered = ref(false)
const sortKey = ref<'slot' | 'power' | 'pct' | 'depart'>('slot')
const sortDesc = ref(false)

const slots = computed(() => assignSlots(props.vehicles))

const rows = computed(() => {
  const list = props.vehicles.map((v) => {
    const pct = v.target_energy_kwh > 0 ? (v.delivered_energy_kwh / v.target_energy_kwh) * 100 : 0
    return {
      v,
      slot: slots.value.get(v.session_id) ?? null,
      power: props.powerMap.get(v.session_id) ?? 0,
      pct: Math.min(100, pct),
      meta: META[effectiveState(v, props.powerMap.get(v.session_id) ?? 0)] ?? META.WAITING,
    }
  })

  const filtered = onlyPowered.value ? list.filter((r) => r.power > 0.001) : list

  const dir = sortDesc.value ? -1 : 1
  return [...filtered].sort((a, b) => {
    switch (sortKey.value) {
      case 'power':
        return (a.power - b.power) * dir
      case 'pct':
        return (a.pct - b.pct) * dir
      case 'depart':
        return a.v.requested_departure_utc.localeCompare(b.v.requested_departure_utc) * dir
      default: {
        // 没有车位号的会话排在最后，不占 P01 的位子
        const av = a.slot ?? 999
        const bv = b.slot ?? 999
        return (av - bv) * dir
      }
    }
  })
})

const totalPower = computed(() => rows.value.reduce((s, r) => s + r.power, 0))
const unassigned = computed(() => props.vehicles.length - slots.value.size)

function sortBy(key: typeof sortKey.value) {
  if (sortKey.value === key) sortDesc.value = !sortDesc.value
  else {
    sortKey.value = key
    sortDesc.value = false
  }
}

const arrow = (key: typeof sortKey.value) =>
  sortKey.value === key ? (sortDesc.value ? '↓' : '↑') : ''
</script>

<template>
  <div class="vt">
    <div class="bar">
      <label class="check">
        <input v-model="onlyPowered" type="checkbox" />
        仅显示供电中
      </label>
      <span class="field-label">
        共 {{ rows.length }} 辆 · 合计 {{ fmtKw(totalPower) }} kW
        <template v-if="unassigned"> · {{ unassigned }} 辆超出车位未编号</template>
      </span>
      <span class="spacer"></span>
      <span class="field-label">容量 {{ fmtKw(capacity) }} kW</span>
    </div>

    <div class="scroll">
      <table class="tbl">
        <thead>
          <tr>
            <th v-if="showSlot" class="th-sort" style="width: 64px" @click="sortBy('slot')">
              车位 <i>{{ arrow('slot') }}</i>
            </th>
            <th style="width: 74px">会话</th>
            <th style="width: 96px">状态</th>
            <th class="tr th-sort" style="width: 92px" @click="sortBy('power')">
              实际功率 <i>{{ arrow('power') }}</i>
            </th>
            <th class="tr" style="width: 96px">已交付</th>
            <th class="tr" style="width: 84px">目标</th>
            <th class="th-sort" style="width: 132px" @click="sortBy('pct')">
              完成度 <i>{{ arrow('pct') }}</i>
            </th>
            <th class="tr th-sort" style="width: 82px" @click="sortBy('depart')">
              离站 <i>{{ arrow('depart') }}</i>
            </th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="r in rows" :key="r.v.session_id">
            <td v-if="showSlot" class="mono strong">{{ r.slot ? slotLabel(r.slot) : '—' }}</td>
            <td class="mono strong">{{ sessionShort(r.v.session_id) }}</td>
            <td><SeverityTag :tone="r.meta.tone" :label="r.meta.label" dot /></td>
            <td class="tr num strong">{{ fmtKw(r.power) }}<i class="u">kW</i></td>
            <td class="tr num">{{ fmtKwh(r.v.delivered_energy_kwh) }}</td>
            <td class="tr num">{{ fmtKwh(r.v.target_energy_kwh) }}</td>
            <td>
              <div class="pct">
                <span class="track"><i :style="{ width: `${Math.max(r.pct, 2)}%` }"></i></span>
                <b class="mono">{{ fmtPctDown(r.pct) }}%</b>
              </div>
            </td>
            <td class="tr mono">{{ shortTime(r.v.requested_departure_utc) }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <p v-if="!rows.length" class="empty-row">
      {{ onlyPowered ? '当前筛选条件下没有记录 · 清除筛选' : '没有车辆在场' }}
      <button v-if="onlyPowered" class="btn sm" @click="onlyPowered = false">清除筛选</button>
    </p>
  </div>
</template>

<style scoped>
.vt {
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.bar {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 2px 0 10px;
}

.check {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 11.5px;
  color: var(--ink-2);
  cursor: pointer;
  user-select: none;
}

.check input {
  accent-color: var(--brand);
  width: 13px;
  height: 13px;
}

.scroll {
  overflow: auto;
  max-height: 420px;
  border-top: 1px solid var(--border);
}

.th-sort {
  cursor: pointer;
  user-select: none;
}

.th-sort i {
  font-style: normal;
  color: var(--brand);
}

.tbl thead th {
  position: sticky;
  top: 0;
  z-index: 1;
  padding-top: 9px;
}

.u {
  font-style: normal;
  font-size: 9px;
  color: var(--muted);
  margin-left: 3px;
}

.pct {
  display: flex;
  align-items: center;
  gap: 8px;
}

.track {
  flex: 1;
  height: 4px;
  background: #eef1f4;
  border-radius: 3px;
  overflow: hidden;
  min-width: 44px;
}

.track i {
  display: block;
  height: 100%;
  background: var(--ink-2);
  border-radius: 3px;
}

.pct b {
  font-size: 11px;
  font-weight: 500;
  color: var(--ink-2);
  width: 34px;
  text-align: right;
}

.empty-row {
  display: flex;
  align-items: center;
  gap: 10px;
  justify-content: center;
  padding: 22px;
  font-size: 12px;
  color: var(--muted);
  border-top: 1px solid var(--grid-line);
}
</style>
