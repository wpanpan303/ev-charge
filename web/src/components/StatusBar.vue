<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useLiveStore } from '@/stores/live'
import { fmtAgo, fmtSimClock, fmtWallClock, parseUtc } from '@/utils/format'

const live = useLiveStore()
const now = ref(Date.now())
let t: number | null = null

onMounted(() => {
  t = window.setInterval(() => (now.value = Date.now()), 1000)
})
onBeforeUnmount(() => {
  if (t) window.clearInterval(t)
})

const links = computed(() => {
  const h = live.health
  // 后端 /health 的三链路布尔可能缺省；缺省时以 state 的 edge_online 兜底
  return [
    { key: 'broker', label: '消息总线', ok: h?.broker },
    { key: 'edge', label: '边缘节点', ok: h?.edge ?? live.state?.edge_online },
    { key: 'db', label: '数据库', ok: h?.database },
  ]
})

const mode = computed(() => live.state?.mode ?? 'CLOUD')

const modeMeta = computed(() => {
  switch (mode.value) {
    case 'CLOUD':
      return { label: '云端调度', tone: 'ok', note: '决策点在云' }
    case 'FALLBACK':
      return { label: '边缘接管', tone: 'warn', note: '云端断链，本地保底' }
    case 'RESYNC':
      return { label: '重新同步', tone: 'info', note: '执行在轨，等待对齐' }
    default:
      return { label: String(mode.value), tone: 'muted', note: '' }
  }
})

const simIso = computed(() => live.state?.execution.sim_time_utc ?? null)
const simTitle = computed(() => (simIso.value ? `仿真时钟（UTC）：${simIso.value}` : '暂无运行'))
const wallTitle = computed(() => `本机时钟：${new Date(now.value).toLocaleString('zh-CN')}`)

const freshness = computed(() => fmtAgo(live.lastOkAt))
const isStale = computed(
  () => Boolean(live.state?.stale) || Boolean(live.stateError),
)
const snapshotOnly = computed(() => isStale.value && Boolean(live.state))

const ageWarn = computed(() => {
  if (!live.lastOkAt) return false
  return now.value - live.lastOkAt > 6000
})

const runPhase = computed(() => {
  const s = live.state?.status
  if (s === 'running' || s === 'started' || s === 'resuming') return { label: '回放中', tone: 'ok' }
  if (s === 'paused') return { label: '已暂停', tone: 'warn' }
  if (s === 'finished') return { label: '已结束', tone: 'muted' }
  return { label: '未开始', tone: 'muted' }
})
</script>

<template>
  <div class="statusbar" role="status" aria-live="polite">
    <div class="links">
      <span v-for="l in links" :key="l.key" class="link">
        <i
          class="dot"
          :class="l.ok === true ? 'on' : l.ok === false ? 'off' : 'unknown'"
          aria-hidden="true"
        />
        {{ l.label }}
        <b class="sr">{{ l.ok === true ? '正常' : l.ok === false ? '异常' : '未知' }}</b>
      </span>
    </div>

    <span class="div" aria-hidden="true"></span>

    <span class="pill mode" :class="modeMeta.tone" :title="modeMeta.note">
      {{ modeMeta.label }}
    </span>
    <span class="pill phase" :class="runPhase.tone">{{ runPhase.label }}</span>

    <span v-if="live.planSwitching" class="pill warn soft" title="execution.command_id 为 null">
      计划切换中
    </span>
    <span v-else-if="snapshotOnly" class="pill warn soft" title="最后一次成功拉取的数据">
      快照（非实时）
    </span>

    <span class="spacer"></span>

    <span class="clocks">
      <span class="pill mono pill-sim" :title="simTitle">
        仿真 {{ fmtSimClock(simIso) }}
      </span>
      <span class="pill mono pill-wall" :title="wallTitle">
        实时 {{ fmtWallClock(now) }}
      </span>
    </span>

    <span class="fresh" :class="{ warn: ageWarn }">
      <span class="field-label">更新</span>
      {{ freshness }}
    </span>
  </div>
</template>

<style scoped>
.statusbar {
  height: var(--statusbar-h);
  flex: none;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 0 var(--space-5);
  background: var(--surface);
  border-bottom: 1px solid var(--border);
  font-size: 12px;
  position: sticky;
  top: var(--topbar-h);
  z-index: 19;
  overflow: hidden;
}

.links {
  display: flex;
  align-items: center;
  gap: 14px;
}

.link {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--ink-2);
  white-space: nowrap;
}

.link .dot.on {
  background: var(--ok);
  box-shadow: 0 0 0 3px rgba(22, 163, 74, 0.12);
}
.link .dot.off {
  background: var(--danger);
  box-shadow: 0 0 0 3px rgba(220, 38, 38, 0.12);
}
.link .dot.unknown {
  background: var(--muted);
}

.div {
  width: 1px;
  height: 16px;
  background: var(--border);
  flex: none;
}

.pill.mode {
  font-weight: 600;
  border-width: 1px;
  border-style: solid;
}
.pill.ok {
  background: var(--ok-bg);
  color: #14803c;
  border-color: #cdeedd;
}
.pill.warn {
  background: var(--warn-bg);
  color: #a55c05;
  border-color: #f3dfbe;
}
.pill.info {
  background: var(--info-bg);
  color: #1d4ed8;
  border-color: #d3e2fb;
}
.pill.muted {
  background: #f1f3f6;
  color: #667085;
  border-color: #e6e9ee;
}
.pill.soft {
  font-weight: 500;
}

.phase {
  background: transparent;
  color: var(--ink-2);
  border: 1px solid var(--border);
}

.clocks {
  display: flex;
  gap: 6px;
}

.fresh {
  font-size: 11px;
  color: var(--muted);
  display: inline-flex;
  align-items: center;
  gap: 5px;
  white-space: nowrap;
  min-width: 96px;
  justify-content: flex-end;
}

.fresh.warn {
  color: var(--warn);
}

.sr {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0 0 0 0);
  white-space: nowrap;
}

@media (max-width: 1360px) {
  .statusbar {
    gap: 8px;
  }
  .links {
    gap: 10px;
  }
  .ctx-text {
    display: none;
  }
}

@media (max-width: 1100px) {
  .fresh,
  .phase {
    display: none;
  }
}
</style>
