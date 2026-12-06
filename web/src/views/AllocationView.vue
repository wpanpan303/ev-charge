<script setup lang="ts">
import { computed } from 'vue'
import VehicleTable from '@/components/VehicleTable.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import EmptyState from '@/components/EmptyState.vue'
import { useMonitor } from '@/composables/useMonitor'
import { fmtKw, fmtPct } from '@/utils/format'
import { effectiveState } from '@/utils/slots'

const live = useMonitor()

const vehicles = computed(() => live.state?.snapshot.vehicles ?? [])
const capacity = computed(() => live.capacity)

const totalPower = computed(() =>
  [...live.actualPowerMap.values()].reduce((s, v) => s + v, 0),
)

const headroom = computed(() => Math.max(0, capacity.value - totalPower.value))
const poweredCount = computed(
  () => [...live.actualPowerMap.values()].filter((p) => p > 0.001).length,
)

const ratio = computed(() =>
  capacity.value ? Math.min(100, (totalPower.value / capacity.value) * 100) : 0,
)

const deferred = computed(() => vehicles.value.length - poweredCount.value)
/** 仍在等电的车（已达标的不算“被推迟”） */
const stillWaiting = computed(
  () =>
    vehicles.value.filter(
      (v) => effectiveState(v, live.actualPowerMap.get(v.session_id) ?? 0) !== 'TARGET_MET',
    ).length,
)
const showDeferral = computed(
  () => live.isRunning && totalPower.value === 0 && stillWaiting.value > 0,
)
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <p class="eyebrow">策略输出 · 车辆 × 功率</p>
        <h1>功率分配</h1>
        <p class="lede">
          本页显示的是<b>设备执行回执</b>里的实际功率（<code class="mono">execution.vehicles[].actual_power_kw</code>），
          与策略计划的差异说明见表格下方。
        </p>
      </div>
    </div>

    <ErrorBanner v-if="live.stateError" :message="live.stateError" :at="live.lastOkAt" @retry="live.refreshAll(true)" />

    <EmptyState v-if="!live.hasRun" kind="no-run" hint="开始运行后，每次控制周期都会刷新这里的分配表。" />

    <template v-else>
      <div class="sums">
        <div class="sum card">
          <p class="field-label">实际输出合计</p>
          <p class="v"><b class="mono">{{ fmtKw(totalPower) }}</b><i>kW</i></p>
          <p class="sub">容量 {{ fmtKw(capacity) }} kW · 占比 {{ fmtPct(ratio) }}%</p>
        </div>
        <div class="sum card">
          <p class="field-label">容量余量</p>
          <p class="v"><b class="mono" :class="{ warn: headroom < capacity * 0.05 }">{{ fmtKw(headroom) }}</b><i>kW</i></p>
          <p class="sub">可再接纳约 {{ Math.floor(headroom / 7) }} 辆满功率车</p>
        </div>
        <div class="sum card">
          <p class="field-label">供电中 / 在场</p>
          <p class="v"><b class="mono">{{ poweredCount }}</b><i>/ {{ vehicles.length }} 辆</i></p>
          <p class="sub">{{ deferred }} 辆当前分配为 0</p>
        </div>
      </div>

      <div class="cap card">
        <div class="cap-hd">
          <span class="field-label">容量占用</span>
          <span class="mono">{{ fmtKw(totalPower) }} / {{ fmtKw(capacity) }} kW</span>
        </div>
        <div class="cap-bar" role="img" :aria-label="`已分配 ${fmtKw(totalPower)} 千瓦，余量 ${fmtKw(headroom)} 千瓦`">
          <i class="used" :style="{ width: `${Math.max(ratio, 0.6)}%` }"></i>
        </div>
        <div class="cap-lg">
          <span><i class="sw used"></i>已分配 {{ fmtKw(totalPower) }} kW</span>
          <span><i class="sw free"></i>余量 {{ fmtKw(headroom) }} kW</span>
        </div>
      </div>

      <section class="card">
        <div class="card-hd">
          <h2>车辆 × 分配</h2>
          <span class="meta">按车位排序 · 点表头可改排序</span>
        </div>
        <div class="card-bd tight">
          <VehicleTable
            :vehicles="vehicles"
            :power-map="live.actualPowerMap"
            :capacity="capacity"
          />
        </div>
      </section>

      <div class="explain">
        <p class="ex-t">为什么有车在场、总功率却是 0？</p>
        <p class="ex-b">
          两阶段 LP 在时间宽裕时会主动推迟充电（等到更便宜或更宽松的时段再充），此时总功率为 0
          属于正常调度结果，不是数据丢失或采集失败。判断依据看三处：车辆状态仍为「等待充电」、
          <code class="mono">execution.command_id</code> 非空、申报离站时间仍在未来。
        </p>
        <p v-if="showDeferral" class="ex-live">
          当前就是这种情形：{{ stillWaiting }} 辆车仍在等电，总功率 {{ fmtKw(totalPower) }} kW，
          调度器把它们挪到了后续时段。
        </p>
      </div>
    </template>
  </div>
</template>

<style scoped>
.lede code {
  font-size: 11.5px;
  background: #f1f3f6;
  padding: 1px 5px;
  border-radius: 4px;
  color: var(--ink-2);
}

.sums {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--space-3);
}

.sum {
  padding: 13px 16px 14px;
}

.v {
  display: flex;
  align-items: baseline;
  gap: 6px;
  margin-top: 3px;
}

.v b {
  font-size: 26px;
  font-weight: 600;
  letter-spacing: -0.02em;
  line-height: 1.2;
}

.v b.warn {
  color: var(--warn);
}

.v i {
  font-style: normal;
  font-size: 11px;
  color: var(--muted);
}

.sub {
  font-size: 11px;
  color: var(--ink-2);
  margin-top: 2px;
}

.cap {
  padding: 12px 16px 14px;
}

.cap-hd {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  margin-bottom: 7px;
}

.cap-hd .mono {
  font-size: 11px;
  color: var(--ink-2);
}

.cap-bar {
  height: 8px;
  border-radius: 4px;
  background: #eef1f4;
  overflow: hidden;
}

.cap-bar .used {
  display: block;
  height: 100%;
  background: var(--brand);
  border-radius: 4px;
  transition: width 0.5s var(--ease);
}

.cap-lg {
  display: flex;
  gap: 16px;
  margin-top: 7px;
  font-size: 10.5px;
  color: var(--ink-2);
}

.cap-lg span {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.sw {
  width: 10px;
  height: 4px;
  border-radius: 2px;
  display: inline-block;
}

.sw.used {
  background: var(--brand);
}
.sw.free {
  background: #dfe4ea;
}

.explain {
  border: 1px solid var(--border);
  border-left: 2px solid var(--brand);
  background: #fbfcfd;
  border-radius: var(--radius-sm);
  padding: 12px 16px 13px;
}

.ex-t {
  font-size: 12.5px;
  font-weight: 650;
}

.ex-b {
  font-size: 11.5px;
  color: var(--ink-2);
  line-height: 1.75;
  margin-top: 3px;
  max-width: 96ch;
}

.ex-b code {
  font-size: 10.5px;
  background: #eef1f4;
  padding: 1px 4px;
  border-radius: 4px;
}

.ex-live {
  margin-top: 7px;
  font-size: 11.5px;
  color: #a55c05;
  background: var(--warn-bg);
  display: inline-block;
  padding: 3px 9px;
  border-radius: 6px;
}
</style>
