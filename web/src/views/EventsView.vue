<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import EventTimeline from '@/components/EventTimeline.vue'
import EmptyState from '@/components/EmptyState.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Drawer from '@/components/Drawer.vue'
import SeverityTag from '@/components/SeverityTag.vue'
import { useLiveStore } from '@/stores/live'
import { buildTimeline, type TimelineItem } from '@/utils/timeline'
import { fmtSimClock } from '@/utils/format'

const live = useLiveStore()
const onlyAbnormal = ref(false)
const current = ref<TimelineItem | null>(null)

onMounted(async () => {
  await live.pollState()
  void live.loadEvents()
})

const all = computed(() => buildTimeline(live.events, 200))

const items = computed(() =>
  onlyAbnormal.value ? all.value.filter((i) => i.tone === 'warn' || i.tone === 'danger') : all.value,
)

const stats = computed(() => {
  const c = { abnormal: 0, fallback: 0, rejected: 0, timeout: 0 }
  for (const i of all.value) {
    if (i.tone === 'warn' || i.tone === 'danger') c.abnormal++
    if (i.label === '进入边缘接管') c.fallback++
    if (i.label === '计划被拒绝') c.rejected++
    if (i.label === '回执超时') c.timeout++
  }
  return c
})

const json = computed(() => (current.value ? JSON.stringify(current.value.raw, null, 2) : ''))

const dist = computed(() => {
  const m = new Map<string, { label: string; tone: string; n: number }>()
  for (const i of all.value) {
    const cur = m.get(i.label) ?? { label: i.label, tone: i.tone, n: 0 }
    cur.n++
    m.set(i.label, cur)
  }
  return [...m.values()].sort((a, b) => b.n - a.n)
})

const acks = computed(() => {
  const list = live.events?.acks ?? []
  return {
    total: list.length,
    accepted: list.filter((a) => a.accepted).length,
    clipped: list.filter((a) => /CLIP/i.test(a.reason)).length,
    rejected: list.filter((a) => !a.accepted && !/TIMEOUT/i.test(a.reason)).length,
    timeout: list.filter((a) => /TIMEOUT/i.test(a.reason)).length,
  }
})
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <p class="eyebrow">控制指令 · 回执 · 降级</p>
        <h1>异常与事件流</h1>
        <p class="lede">
          倒序展示最近 {{ all.length }} 条控制面事件。巡检通过的回执（ACCEPTED）不逐条列出 ——
          每次控制周期都有一条，会把异常淹没。
        </p>
      </div>
      <button class="btn" :disabled="!live.state" @click="live.loadEvents(true)">刷新事件</button>
    </div>

    <ErrorBanner v-if="live.stateError" :message="live.stateError" :at="live.lastOkAt" @retry="live.refreshAll(true)" />

    <EmptyState v-if="!live.hasRun" kind="no-run" hint="开始运行后，控制面事件会在这里按时间倒序累积。" />

    <template v-else>
      <div class="counts">
        <div class="c">
          <span class="field-label">事件总数</span>
          <b class="mono">{{ all.length }}</b>
        </div>
        <div class="c">
          <span class="field-label">异常</span>
          <b class="mono" :class="{ hot: stats.abnormal > 0 }">{{ stats.abnormal }}</b>
        </div>
        <div class="c">
          <span class="field-label">进入降级</span>
          <b class="mono" :class="{ hot: stats.fallback > 0 }">{{ stats.fallback }}</b>
        </div>
        <div class="c">
          <span class="field-label">拒绝 / 超时</span>
          <b class="mono" :class="{ hot: stats.rejected + stats.timeout > 0 }">
            {{ stats.rejected }} / {{ stats.timeout }}
          </b>
        </div>
        <span class="spacer"></span>
        <label class="check">
          <input v-model="onlyAbnormal" type="checkbox" />
          只看异常
        </label>
      </div>

      <div class="evgrid">
        <section class="card">
          <div class="card-hd">
            <h2>时间线</h2>
            <span class="meta">仿真时钟 · 倒序 · {{ items.length }} 条</span>
          </div>
          <div class="card-bd">
            <EventTimeline :items="items" :payload="live.events" :loading="!live.events" />
            <p v-if="onlyAbnormal && !items.length" class="filtered">
              当前筛选条件下没有记录 · 取消勾选可看全部
            </p>
            <div class="dist">
              <span class="field-label">类型分布</span>
              <span v-for="d in dist" :key="d.label" class="dchip">
                <i :class="d.tone" aria-hidden="true"></i>{{ d.label }}
                <b class="mono">{{ d.n }}</b>
              </span>
            </div>
          </div>
        </section>

        <aside class="side">
          <section class="card">
            <div class="card-hd">
            <h2>回执概览</h2>
            <span class="meta">最近 {{ acks.total }} 条</span>
          </div>
            <dl class="acks card-bd tight">
              <div><dt>回执总数</dt><dd class="mono">{{ acks.total }}</dd></div>
              <div><dt>已接受（含裁剪）</dt><dd class="mono">{{ acks.accepted }}</dd></div>
              <div><dt>裁剪</dt><dd class="mono">{{ acks.clipped }}</dd></div>
              <div><dt>拒绝</dt><dd class="mono">{{ acks.rejected }}</dd></div>
              <div><dt>超时</dt><dd class="mono">{{ acks.timeout }}</dd></div>
            </dl>
          </section>

          <section class="card guide">
            <div class="card-hd"><h2>判读说明</h2></div>
            <ul>
              <li><b>什么算异常</b>计划被裁剪（ACCEPTED_CLIPPED）、被拒绝、回执超时、进入 FALLBACK、功率超限。</li>
              <li><b>为什么不列 ACCEPTED</b>每 300 仿真秒一条，整场 1000+ 条，会把真正的异常淹没。计数在顶部。</li>
              <li><b>事件不等于指标</b>这里记录控制面动作；负荷、满意度等业务指标在「运行记录」页。</li>
            </ul>
          </section>
        </aside>
      </div>
    </template>

    <Drawer :open="!!current" title="事件详情" @close="current = null">
      <template v-if="current">
        <div class="d-top">
          <SeverityTag :tone="current.tone" :label="current.label" />
          <span class="mono t">{{ fmtSimClock(current.at) }}</span>
        </div>
        <p class="d-detail">{{ current.detail || '无附加说明' }}</p>
        <dl class="d-rows">
          <div><dt>引用</dt><dd class="mono">{{ current.ref }}</dd></div>
          <div><dt>仿真时刻</dt><dd class="mono">{{ current.at }}</dd></div>
        </dl>
        <p class="field-label" style="margin-top: 16px">原始记录</p>
        <pre class="raw">{{ json }}</pre>
        <p class="raw-note">
          文案按后端原样展示，不做二次转码 —— 后端存在非 UTF-8 残留时保留原样，避免把编码问题伪装成正常中文。
        </p>
      </template>
    </Drawer>
  </div>
</template>

<style scoped>
.counts {
  display: flex;
  align-items: baseline;
  gap: 30px;
  padding: 12px 16px 13px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
}

.c {
  display: flex;
  flex-direction: column;
  gap: 1px;
}

.c b {
  font-size: 19px;
  font-weight: 600;
  letter-spacing: -0.02em;
  line-height: 1.3;
}

.c b.hot {
  color: var(--warn);
}

.check {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: 12px;
  color: var(--ink-2);
  cursor: pointer;
  user-select: none;
}

.check input {
  accent-color: var(--brand);
  width: 14px;
  height: 14px;
}

.evgrid {
  display: grid;
  grid-template-columns: minmax(0, 1.7fr) minmax(0, 1fr);
  gap: var(--space-3);
  align-items: start;
}

.side {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  min-width: 0;
}

.acks {
  display: flex;
  flex-direction: column;
  margin: 0;
}

.acks > div {
  display: flex;
  justify-content: space-between;
  padding: 5.5px 0;
  border-bottom: 1px dashed #eff2f5;
}

.acks > div:last-child {
  border-bottom: none;
}

.acks dt {
  font-size: 11.5px;
  color: var(--muted);
}

.acks dd {
  margin: 0;
  font-size: 12px;
  color: var(--ink);
}

.guide ul {
  margin: 0;
  padding: 8px 16px 14px;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.guide li {
  font-size: 11px;
  color: var(--ink-2);
  line-height: 1.7;
  padding-left: 10px;
  border-left: 2px solid var(--grid-line);
}

.guide b {
  display: block;
  font-size: 11.5px;
  color: var(--ink);
  font-weight: 600;
}

@media (max-width: 1360px) {
  .evgrid {
    grid-template-columns: 1fr;
  }
}

.dist {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 14px;
  padding: 10px 2px 2px;
  border-top: 1px solid var(--grid-line);
  margin-top: 10px;
}

.dchip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11px;
  color: var(--ink-2);
}

.dchip i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--muted);
}

.dchip i.ok {
  background: var(--ok);
}
.dchip i.warn {
  background: var(--warn);
}
.dchip i.danger {
  background: var(--danger);
}
.dchip i.info {
  background: var(--info);
}

.dchip b {
  font-weight: 600;
  color: var(--ink);
}

.filtered {
  padding: 18px;
  text-align: center;
  font-size: 12px;
  color: var(--muted);
  border-top: 1px solid var(--grid-line);
}

.d-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.d-top .t {
  font-size: 11px;
  color: var(--muted);
}

.d-detail {
  margin-top: 12px;
  font-size: 12.5px;
  color: var(--ink);
  line-height: 1.75;
}

.d-rows {
  margin: 14px 0 0;
  display: flex;
  flex-direction: column;
}

.d-rows > div {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  padding: 6px 0;
  border-bottom: 1px dashed #eff2f5;
}

dt {
  font-size: 11.5px;
  color: var(--muted);
}

dd {
  margin: 0;
  font-size: 11.5px;
  color: var(--ink);
  word-break: break-all;
  text-align: right;
}

.raw {
  margin: 6px 0 0;
  padding: 10px 12px;
  background: #f7f9fa;
  border: 1px solid var(--grid-line);
  border-radius: 8px;
  font-family: var(--font-num);
  font-size: 10px;
  line-height: 1.7;
  color: #3b4654;
  overflow: auto;
  max-height: 300px;
  white-space: pre-wrap;
  word-break: break-all;
}

.raw-note {
  margin-top: 10px;
  font-size: 10.5px;
  color: var(--muted);
  line-height: 1.65;
}
</style>
