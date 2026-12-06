<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { useLiveStore } from '@/stores/live'
import { exportUrl } from '@/api/endpoints'
import { fmtAgo, fmtSimClock } from '@/utils/format'

const live = useLiveStore()

onMounted(async () => {
  if (!live.state) await live.pollState()
  if (!live.health) void live.pollHealth()
})

const src = computed(() => live.health?.data_source ?? null)
const sha = computed(() => src.value?.source_sha256 ?? '')
const sha12 = computed(() => (sha.value ? sha.value.slice(0, 12) : '—'))
const runId = computed(() => live.state?.run_id ?? '')

const facts = computed(() => [
  { k: '数据模式', v: live.health?.data_mode ?? live.state?.data_mode ?? '—' },
  { k: '来源类型', v: src.value?.kind ?? '—' },
  { k: '采集方式', v: src.value?.acquisition ?? '—' },
  { k: '会话记录数', v: `${src.value?.source_record_count ?? '—'} 条` },
  { k: '分页页数', v: `${src.value?.page_count ?? '—'} 页` },
  {
    k: '查询窗口',
    v: src.value?.query_window_utc
      ? `${fmtSimClock(src.value.query_window_utc.start_utc)} → ${fmtSimClock(src.value.query_window_utc.end_utc)}`
      : '—',
  },
  { k: '下载时刻', v: src.value?.downloaded_at_utc ? fmtSimClock(src.value.downloaded_at_utc) : '—' },
  { k: '源文件', v: src.value?.source_file ?? '—' },
])

const endpoints = [
  { m: 'GET', p: '/state', use: '总览 / 站级 / 分配 每 1.5 秒轮询' },
  { m: 'GET', p: '/health', use: '三条链路、策略与求解器、数据来源' },
  { m: 'GET', p: '/series?compact=true', use: '功率曲线，进页面拉一次，30 秒或手动刷新' },
  { m: 'GET', p: '/metrics', use: '运行记录页的结算指标' },
  { m: 'GET', p: '/events', use: '事件流与回执' },
  { m: 'GET', p: '/batch/latest', use: '实验页的策略×容量档对比' },
  { m: 'POST', p: '/runs/start · pause · finish', use: '运行控制，仅运行配置页可触发' },
  { m: 'POST', p: '/site/capacity · cloud-link', use: '容量调整与断云注入' },
]
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <p class="eyebrow">来源 · 校验 · 运行包</p>
        <h1>数据与导出</h1>
        <p class="lede">
          这份界面上的每个数字都能追到来源：数据集的 SHA256、拉取页数、会话条数，以及本次运行的 ID。
        </p>
      </div>
      <a v-if="runId" class="btn primary" :href="exportUrl(runId)" download>导出运行包</a>
      <button v-else class="btn" disabled>暂无运行可导出</button>
    </div>

    <div class="grid-2">
      <section class="card">
        <div class="card-hd">
          <h2>数据来源</h2>
          <span class="meta">{{ live.health ? '来自 /health' : '未获取' }}</span>
        </div>
        <div class="card-bd">
          <div class="seal">
            <p class="field-label">SHA256 指纹（前 12 位）</p>
            <p class="hash mono" :title="sha">{{ sha12 }}</p>
            <p class="seal-note">
              原始数据集指纹随界面展示，用于证明回放的不是临时伪造数据。完整值在悬停提示中。
            </p>
          </div>
          <dl class="rows">
            <div v-for="f in facts" :key="f.k">
              <dt>{{ f.k }}</dt>
              <dd :class="{ mono: f.k !== '来源类型' && f.k !== '采集方式' }">{{ f.v }}</dd>
            </div>
          </dl>
          <p class="src-link">
            官方数据集：<a :href="src?.source_url" target="_blank" rel="noreferrer">{{
              src?.source_url ?? '—'
            }}</a>
          </p>
        </div>
      </section>

      <section class="card">
        <div class="card-hd">
          <h2>导出</h2>
          <span class="meta">ZIP 直下</span>
        </div>
        <div class="card-bd">
          <p class="desc">
            运行包包含该场回放的会话台账、执行回执、事件日志与结算指标，用于离线复核或交给评审。
            导出是只读操作，不会改动运行状态。
          </p>
          <div class="export-row">
            <code class="mono path">GET /api/runs/{{ runId || '&lt;run_id&gt;' }}/export</code>
            <a v-if="runId" class="btn" :href="exportUrl(runId)" download>下载 ZIP</a>
          </div>
          <dl class="rows compact">
            <div><dt>本次运行</dt><dd class="mono">{{ runId || '—' }}</dd></div>
            <div><dt>最后更新</dt><dd>{{ fmtAgo(live.lastOkAt) }}</dd></div>
            <div><dt>边缘链路</dt><dd>{{ live.state?.edge_online ? '在线' : '离线' }}</dd></div>
          </dl>
          <p class="hint">
            28 天逐日汇总为静态文件 <code class="mono">public/data/b_28d_summary.json</code>，
            与服务端解耦，断网也能打开实验页的历史对比。
          </p>
        </div>
      </section>
    </div>

    <section class="card">
      <div class="card-hd">
        <h2>接口清单</h2>
        <span class="meta">前端只经由 /api 前缀，由 Vite 代理转发</span>
      </div>
      <div class="card-bd tight">
        <table class="tbl">
          <thead>
            <tr>
              <th style="width: 74px">方法</th>
              <th style="width: 300px">路径</th>
              <th>用途</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="e in endpoints" :key="e.p">
              <td>
                <span class="m" :class="e.m.toLowerCase()">{{ e.m }}</span>
              </td>
              <td class="mono strong">{{ e.p }}</td>
              <td>{{ e.use }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>

<style scoped>
.seal {
  background: #f8fafb;
  border: 1px dashed var(--border);
  border-radius: var(--radius-sm);
  padding: 12px 14px;
  margin-bottom: 12px;
}

.hash {
  font-size: 21px;
  font-weight: 600;
  letter-spacing: 0.06em;
  margin-top: 2px;
}

.seal-note {
  font-size: 10.5px;
  color: var(--muted);
  line-height: 1.6;
  margin-top: 3px;
}

.rows {
  display: flex;
  flex-direction: column;
  margin: 0;
}

.rows > div {
  display: flex;
  justify-content: space-between;
  gap: 14px;
  padding: 6px 0;
  border-bottom: 1px dashed #eff2f5;
}

.rows > div:last-child {
  border-bottom: none;
}

dt {
  font-size: 11.5px;
  color: var(--muted);
  white-space: nowrap;
}

dd {
  margin: 0;
  font-size: 11.5px;
  color: var(--ink);
  text-align: right;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 68%;
}

.src-link {
  font-size: 10.5px;
  color: var(--muted);
  margin-top: 10px;
  padding-top: 9px;
  border-top: 1px solid var(--grid-line);
  word-break: break-all;
}

.src-link a {
  color: var(--brand);
}

.desc {
  font-size: 11.5px;
  color: var(--ink-2);
  line-height: 1.7;
}

.export-row {
  display: flex;
  align-items: center;
  gap: 10px;
  margin: 12px 0;
  padding: 10px 12px;
  background: #f8fafb;
  border: 1px solid var(--grid-line);
  border-radius: var(--radius-sm);
}

.path {
  flex: 1;
  font-size: 10.5px;
  color: var(--ink-2);
  word-break: break-all;
}

.hint {
  margin-top: 10px;
  font-size: 10.5px;
  color: var(--muted);
  line-height: 1.65;
  border-top: 1px solid var(--grid-line);
  padding-top: 9px;
}

.hint code {
  font-size: 10px;
}

.m {
  font-family: var(--font-num);
  font-size: 10px;
  font-weight: 600;
  letter-spacing: 0.04em;
  padding: 2px 6px;
  border-radius: 4px;
  background: #eef1f4;
  color: var(--ink-2);
}

.m.post {
  background: var(--brand-tint);
  color: var(--brand);
}
</style>
