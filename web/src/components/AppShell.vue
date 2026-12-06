<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { RouterLink, RouterView, useRoute } from 'vue-router'
import StatusBar from './StatusBar.vue'
import { useLiveStore } from '@/stores/live'

const route = useRoute()
const live = useLiveStore()

interface NavItem {
  to: string
  label: string
  icon: string[]
}
interface NavGroup {
  label: string
  items: NavItem[]
}

const icon = {
  gauge: ['M2.5 11.5a5.5 5.5 0 1 1 11 0', 'M8 10.2 10.4 7.4'],
  grid: [
    'M2.5 2.5h4.6v4.6H2.5z',
    'M8.9 2.5h4.6v4.6H8.9z',
    'M2.5 8.9h4.6v4.6H2.5z',
    'M8.9 8.9h4.6v4.6H8.9z',
  ],
  bars: ['M3.2 13.2V9.4', 'M8 13.2V4.6', 'M12.8 13.2V7'],
  line: ['M2.5 2.5v11h11', 'M4.6 10.4l3-3.4 2.6 1.8 3.2-4.2'],
  list: ['M3 4.6h10', 'M3 8h10', 'M3 11.4h6.4'],
  pulse: ['M1.8 8h2.6l1.5-4.2L8.4 12l1.5-4h4.3'],
  sliders: ['M2.4 4.6h11.2', 'M2.4 11.4h11.2', 'M6.2 2.9v3.4', 'M9.9 9.7v3.4'],
  db: ['M8 2.4c2.9 0 5.1.9 5.1 2s-2.2 2-5.1 2-5.1-.9-5.1-2 2.2-2 5.1-2Z', 'M2.9 4.4v7.2c0 1.1 2.2 2 5.1 2s5.1-.9 5.1-2V4.4'],
  cube: ['M8 2.3 13.3 5.4v5.3L8 13.7 2.7 10.7V5.4z', 'M2.7 5.4 8 8.5l5.3-3.1', 'M8 8.5v5.2'],
}

const groups: NavGroup[] = [
  {
    label: '监控',
    items: [
      { to: '/', label: '总览大屏', icon: icon.gauge },
      { to: '/station', label: '站级拓扑', icon: icon.grid },
      { to: '/allocation', label: '功率分配', icon: icon.bars },
    ],
  },
  {
    label: '分析',
    items: [
      { to: '/experiment', label: '实验与对比', icon: icon.line },
      { to: '/runs', label: '运行记录', icon: icon.list },
      { to: '/events', label: '异常与事件流', icon: icon.pulse },
    ],
  },
  {
    label: '系统',
    items: [
      { to: '/scenario', label: '场景编辑', icon: icon.cube },
      { to: '/settings', label: '运行配置', icon: icon.sliders },
      { to: '/data', label: '数据与导出', icon: icon.db },
    ],
  },
]

onMounted(() => {
  // 只拉一次，不轮询：任何页面刷新都不会启动仿真
  if (!live.state) void live.pollState()
  if (!live.health) void live.pollHealth()
})

const runShort = computed(() =>
  live.state?.run_id ? live.state.run_id.slice(0, 8) : 'NO-RUN',
)

/** 自由仿真页与回放无关：三链路状态条和运行摘要属于回放，那边不显示 */
const isScenario = computed(() => route.path === '/scenario')

async function refresh() {
  live.busy = 'refresh'
  try {
    await live.refreshAll(true)
  } finally {
    live.busy = null
  }
}
</script>

<template>
  <div class="shell">
    <aside class="rail">
      <div class="brand">
        <span class="mark" aria-hidden="true">
          <svg viewBox="0 0 24 24" width="17" height="17">
            <path d="M6 17V11" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" />
            <path d="M12 17V6.5" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" />
            <path d="M18 17V9" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" />
            <circle cx="18" cy="5" r="1.6" fill="currentColor" />
          </svg>
        </span>
        <span class="wordmark">
          <b>有序充电</b>
          <i>orchestrated charging</i>
        </span>
      </div>

      <nav aria-label="主导航">
        <div v-for="g in groups" :key="g.label" class="nav-group">
          <p class="nav-label">{{ g.label }}</p>
          <RouterLink
            v-for="item in g.items"
            :key="item.to"
            :to="item.to"
            class="nav-item"
            :class="{ active: route.path === item.to }"
            :aria-current="route.path === item.to ? 'page' : undefined"
          >
            <svg viewBox="0 0 16 16" width="15" height="15" aria-hidden="true">
              <path
                v-for="(d, i) in item.icon"
                :key="i"
                :d="d"
                fill="none"
                stroke="currentColor"
                stroke-width="1.5"
                stroke-linecap="round"
                stroke-linejoin="round"
              />
            </svg>
            <span>{{ item.label }}</span>
          </RouterLink>
        </div>
      </nav>

      <div class="rail-foot">
        <p class="mono">v0.1 · vue3</p>
        <p>站点级调度 · 只读回放</p>
      </div>
    </aside>

    <div class="main">
      <header class="topbar">
        <div class="ctx">
          <span class="mono run">{{ isScenario ? 'SANDBOX' : `RUN ${runShort}` }}</span>
          <span class="rule" aria-hidden="true"></span>
          <span class="ctx-text">
            {{
              isScenario
                ? '自由仿真 · 本机会话 · 不写入后端、不产生运行记录'
                : 'ACN-Data 真实会话回放 · 站容量 60 kW'
            }}
          </span>
        </div>
        <div class="acts">
          <span v-if="live.isMock" class="tag warn" title="mock 数据，非后端真实运行">MOCK</span>
          <button
            v-if="!isScenario"
            class="btn sm ghost"
            :disabled="live.busy === 'refresh'"
            @click="refresh"
          >
            <svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true">
              <path
                d="M13 8a5 5 0 1 1-1.6-3.7M13 2.6V5h-2.4"
                fill="none"
                stroke="currentColor"
                stroke-width="1.5"
                stroke-linecap="round"
                stroke-linejoin="round"
              />
            </svg>
            {{ live.busy === 'refresh' ? '刷新中' : '刷新数据' }}
          </button>
        </div>
      </header>

      <StatusBar v-if="!isScenario" />

      <main class="content">
        <RouterView v-slot="{ Component }">
          <component :is="Component" />
        </RouterView>
      </main>
    </div>
  </div>
</template>

<style scoped>
.shell {
  display: flex;
  min-height: 100vh;
  align-items: stretch;
}

/* ---------- 左侧导航 ---------- */
.rail {
  width: var(--rail-w);
  flex: none;
  position: sticky;
  top: 0;
  height: 100vh;
  display: flex;
  flex-direction: column;
  background: var(--surface);
  border-right: 1px solid var(--border);
  padding: 18px 12px 14px;
}

.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 0 6px 18px;
}

.mark {
  width: 28px;
  height: 28px;
  border-radius: 8px;
  background: var(--brand);
  color: #fff;
  display: grid;
  place-items: center;
  flex: none;
}

.wordmark {
  display: flex;
  flex-direction: column;
  line-height: 1.15;
  min-width: 0;
}

.wordmark b {
  font-size: 13.5px;
  font-weight: 650;
  letter-spacing: 0.02em;
}

.wordmark i {
  font-style: normal;
  font-family: var(--font-num);
  font-size: 8.5px;
  letter-spacing: 0.09em;
  color: var(--muted);
  text-transform: uppercase;
  white-space: nowrap;
}

nav {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.nav-label {
  font-family: var(--font-num);
  font-size: 10px;
  letter-spacing: 0.16em;
  color: #a6b0bd;
  padding: 0 8px 5px;
  text-transform: uppercase;
}

.nav-item {
  display: flex;
  align-items: center;
  gap: 9px;
  height: 33px;
  padding: 0 9px;
  margin-bottom: 1px;
  border-radius: 8px;
  color: var(--ink-2);
  font-size: 13px;
  position: relative;
  transition: background 0.14s var(--ease), color 0.14s var(--ease);
}

.nav-item svg {
  color: #8794a3;
  flex: none;
}

.nav-item:hover {
  background: #f7f9fa;
  color: var(--ink);
}

.nav-item.active {
  background: var(--brand-tint);
  color: var(--brand);
  font-weight: 600;
}

.nav-item.active svg {
  color: var(--brand);
}

.nav-item.active::before {
  content: '';
  position: absolute;
  left: -12px;
  top: 8px;
  bottom: 8px;
  width: 2px;
  border-radius: 0 2px 2px 0;
  background: var(--brand);
}

.rail-foot {
  margin-top: auto;
  padding: 12px 8px 0;
  border-top: 1px solid var(--grid-line);
  color: var(--muted);
  font-size: 10.5px;
  line-height: 1.6;
}

.rail-foot .mono {
  font-size: 10px;
  letter-spacing: 0.04em;
}

/* ---------- 右侧主区 ---------- */
.main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.topbar {
  height: var(--topbar-h);
  flex: none;
  position: sticky;
  top: 0;
  z-index: 20;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding: 0 var(--space-5);
  background: rgba(246, 247, 249, 0.92);
  backdrop-filter: blur(8px);
  border-bottom: 1px solid var(--border);
}

.ctx {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.ctx .run {
  font-size: 10.5px;
  letter-spacing: 0.1em;
  color: var(--brand);
  background: var(--brand-tint);
  border-radius: 4px;
  padding: 2px 7px;
  white-space: nowrap;
}

.ctx .rule {
  width: 12px;
  height: 1px;
  background: var(--border);
}

.ctx-text {
  font-size: 12px;
  color: var(--ink-2);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.acts {
  display: flex;
  align-items: center;
  gap: 8px;
}

.btn.ghost {
  background: transparent;
  color: var(--ink-2);
}

.content {
  flex: 1;
  min-width: 0;
}

@media (max-width: 1280px) {
  .rail {
    width: 68px;
    padding: 18px 8px 14px;
  }
  .wordmark,
  .nav-label,
  .rail-foot {
    display: none;
  }
  .brand {
    justify-content: center;
    padding: 0 0 18px;
  }
  .nav-item {
    justify-content: center;
    padding: 0;
  }
  .nav-item span {
    display: none;
  }
  .nav-item.active::before {
    left: -8px;
  }
  .topbar {
    padding: 0 var(--space-4);
  }
}
</style>
