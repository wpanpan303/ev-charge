<script setup lang="ts">
import { computed, onMounted, ref, shallowRef, watch } from 'vue'
import BayView from '@/components/BayView.vue'
import StationDetail from '@/components/StationDetail.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import EmptyState from '@/components/EmptyState.vue'
import { useMonitor } from '@/composables/useMonitor'
import { baysFromVehicles, layoutBays, BAY_COUNT } from '@/utils/bays'
import { fmtKw, sessionShort } from '@/utils/format'
import { loadScene } from '@/scene/loader'
import type { SceneModel } from '@/scene/scene'

const live = useMonitor()
const selected = ref<number | null>(null)
const onlyCharging = ref(false)
const model = shallowRef<SceneModel | null>(null)

const vehicles = computed(() => live.state?.snapshot.vehicles ?? [])

/**
 * 车位映射始终基于全部在场车辆：筛选只影响显示，不改变车位号。
 * 3D 与 2D 吃同一个 cells，切换视图不会让 P01 换人。
 */
const cells = computed(() => layoutBays(baysFromVehicles(vehicles.value, live.actualPowerMap, sessionShort)))

const detailVehicle = computed(() => {
  if (!selected.value) return null
  const cell = cells.value.find((c) => c.bay === selected.value)
  if (!cell?.id) return null
  return vehicles.value.find((v) => v.session_id === cell.id) ?? null
})

const detailPower = computed(() =>
  detailVehicle.value ? (live.actualPowerMap.get(detailVehicle.value.session_id) ?? 0) : 0,
)

const stats = computed(() => {
  const c = { charging: 0, queued: 0, waiting: 0, met: 0 }
  for (const cell of cells.value) {
    if (cell.state === 'CHARGING') c.charging++
    else if (cell.state === 'QUEUED') c.queued++
    else if (cell.state === 'WAITING') c.waiting++
    else if (cell.state === 'TARGET_MET') c.met++
  }
  return c
})

const overflow = computed(() => {
  const extra = vehicles.value.length - BAY_COUNT
  if (extra <= 0) return null
  return `同期会话 ${vehicles.value.length} 个，超过 ${BAY_COUNT} 个物理车位：多出的 ${extra} 个会话不分配车位，可在「功率分配」中查看。这是会话数大于车位的真实情形，不在前端伪造车位。`
})

const note =
  '车位号由前端按接入顺序稳定映射（后端只给 station_id，不提供物理车位）；功率取自执行回执，状态取自决策快照，两者可能相差一个控制周期。'

onMounted(async () => {
  try {
    model.value = await loadScene()
  } catch {
    // 几何缺失时 3D 按钮自动禁用，页面照常用 2D
    model.value = null
  }
})

/** 首次拿到数据时自动选中有车的第一个车位，避免右栏空着 */
watch(
  () => vehicles.value.map((v) => v.session_id).join(','),
  () => {
    if (selected.value && detailVehicle.value) return
    const first = cells.value.find((c) => c.id)
    if (first) selected.value = first.bay
  },
  { immediate: true },
)
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <p class="eyebrow">20 车位 · 单桩状态</p>
        <h1>站级拓扑</h1>
        <p class="lede">
          等距场景按队友的站点模型原样绘制：158 个盒子、20 个车位、11 段车模。车身颜色就是状态，点车或点格子看读数。
        </p>
      </div>
      <label class="check">
        <input v-model="onlyCharging" type="checkbox" />
        只看在充
      </label>
    </div>

    <ErrorBanner v-if="live.stateError" :message="live.stateError" :at="live.lastOkAt" @retry="live.refreshAll(true)" />

    <EmptyState v-if="!live.hasRun" kind="no-run" hint="开始运行后，20 个车位会随会话接入逐个点亮。" />

    <template v-else>
      <div class="strip">
        <div class="s">
          <span class="field-label">在场</span>
          <b class="mono">{{ vehicles.length }}</b><i>辆</i>
        </div>
        <div class="s">
          <span class="field-label">在充</span>
          <b class="mono ok">{{ stats.charging }}</b><i>辆</i>
        </div>
        <div class="s">
          <span class="field-label">等待</span>
          <b class="mono info">{{ stats.queued + stats.waiting }}</b><i>辆</i>
        </div>
        <div class="s">
          <span class="field-label">目标已达</span>
          <b class="mono">{{ stats.met }}</b><i>辆</i>
        </div>
        <span class="spacer"></span>
        <div class="s">
          <span class="field-label">执行侧总功率</span>
          <b class="mono">{{ fmtKw(live.sitePower) }}</b><i>kW</i>
        </div>
      </div>

      <div class="layout">
        <section class="card grid-card">
          <div class="card-hd">
            <h2>车位视图</h2>
            <span class="meta">同一份映射 · 两种渲染</span>
          </div>
          <div class="card-bd">
            <BayView
              :cells="cells"
              :selected="selected"
              :model="model"
              :only-charging="onlyCharging"
              :overflow="overflow"
              :note="note"
              :height="540"
              @select="selected = $event"
            />
          </div>
        </section>

        <StationDetail :slot="selected" :vehicle="detailVehicle" :power="detailPower" />
      </div>
    </template>
  </div>
</template>

<style scoped>
.check {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: 12px;
  color: var(--ink-2);
  cursor: pointer;
  user-select: none;
  padding-bottom: 4px;
}

.check input {
  accent-color: var(--brand);
  width: 14px;
  height: 14px;
}

.strip {
  display: flex;
  align-items: baseline;
  gap: 26px;
  padding: 11px 16px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
}

.s {
  display: flex;
  align-items: baseline;
  gap: 5px;
}

.s b {
  font-size: 17px;
  font-weight: 600;
  letter-spacing: -0.02em;
}

.s b.ok {
  color: #14803c;
}
.s b.info {
  color: #1d4ed8;
}

.s i {
  font-style: normal;
  font-size: 10px;
  color: var(--muted);
}

.layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 330px;
  gap: var(--space-3);
  align-items: start;
}

.grid-card {
  min-width: 0;
}

@media (max-width: 1440px) {
  .layout {
    grid-template-columns: minmax(0, 1fr) 300px;
  }
}
</style>
