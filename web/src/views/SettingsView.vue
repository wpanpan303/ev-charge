<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useLiveStore } from '@/stores/live'
import { describeError } from '@/api/http'
import {
  finishRun,
  injectCloudLoss,
  pauseRun,
  setCapacity,
  startRun,
} from '@/api/endpoints'
import { fmtKw, fmtSimClock } from '@/utils/format'
import SeverityTag from '@/components/SeverityTag.vue'

const live = useLiveStore()

const capacityInput = ref(60)
const cloudSeconds = ref(600)
const confirming = ref<string | null>(null)
const busy = ref<string | null>(null)
const msg = ref<{ text: string; tone: 'ok' | 'danger' } | null>(null)
const log = ref<{ at: string; text: string; tone: 'ok' | 'danger' }[]>([])

onMounted(async () => {
  if (!live.state) await live.pollState()
  capacityInput.value = live.capacity
  void live.loadMetrics()
})

const fm = computed(() => live.metrics?.formal_metrics ?? null)
const fmtMs = (v?: number) => (v == null ? '—' : `${v.toFixed(1)} ms`)

const runId = computed(() => live.state?.run_id ?? '')
const status = computed(() => live.state?.status ?? 'idle')

// 后端 /state.status 直接来自事件类型：started / resumed / paused / finished
const ACTIVE_STATUS = new Set(['started', 'resumed', 'running', 'resuming'])
const isRunning = computed(() => ACTIVE_STATUS.has(status.value))

const statusMeta = computed(() => {
  switch (status.value) {
    case 'started':
    case 'resumed':
    case 'running':
    case 'resuming':
      return { label: '运行中', tone: 'ok' as const }
    case 'pending':
      return { label: '启动中', tone: 'warn' as const }
    case 'paused':
      return { label: '已暂停', tone: 'warn' as const }
    case 'finished':
      return { label: '已结束', tone: 'muted' as const }
    default:
      return { label: '未开始', tone: 'muted' as const }
  }
})

async function run(action: string, fn: () => Promise<unknown>, okText: string) {
  busy.value = action
  msg.value = null
  try {
    await fn()
    msg.value = { text: okText, tone: 'ok' }
    log.value.unshift({
      at: new Date().toLocaleTimeString('zh-CN', { hour12: false }),
      text: okText,
      tone: 'ok',
    })
    await live.refreshAll(true)
    capacityInput.value = live.capacity
  } catch (e) {
    msg.value = { text: describeError(e), tone: 'danger' }
    log.value.unshift({
      at: new Date().toLocaleTimeString('zh-CN', { hour12: false }),
      text: `操作失败 · ${describeError(e)}`,
      tone: 'danger',
    })
  } finally {
    busy.value = null
    confirming.value = null
  }
}

const actions = computed(() => [
  {
    key: 'start',
    title: '开始回放',
    desc: '从首条会话重新回放，仿真时钟重置到 2019-05-01 14:43:42。会写入新的运行记录。',
    label: '开始',
    tone: 'primary',
    disabled: isRunning.value || !!busy.value,
    run: () => run('start', startRun, '已请求开始回放'),
    needConfirm: false,
  },
  {
    key: status.value === 'paused' ? 'resume' : 'pause',
    title: status.value === 'paused' ? '继续回放' : '暂停回放',
    desc:
      status.value === 'paused'
        ? '从暂停时刻继续推进，不重置时钟，不产生新的运行记录。'
        : '冻结仿真时钟与策略调用；边缘节点保持最后一份计划继续执行，因此负荷曲线可能仍有读数。',
    label: status.value === 'paused' ? '继续' : '暂停',
    tone: '',
    disabled: !runId || status.value === 'finished' || !!busy.value,
    run: () => run('pause', () => pauseRun(runId.value, status.value === 'paused'), '已请求切换运行状态'),
    needConfirm: false,
  },
  {
    key: 'finish',
    title: '结束运行',
    desc: '停止回放并结算指标，仿真时钟重置。结束后本页读数变为最终结算值，不可继续推进。',
    label: '结束',
    tone: 'danger',
    disabled: !runId || !!busy.value,
    run: () => run('finish', () => finishRun(runId.value), '已请求结束，时钟将重置'),
    needConfirm: true,
  },
])
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <p class="eyebrow">控制动作 · 均需显式确认</p>
        <h1>运行配置</h1>
        <p class="lede">
          这里的每个按钮都会改变后端状态。页面本身是只读的 —— 刷新、切页、停留都不会启动或停止仿真。
        </p>
      </div>
      <SeverityTag :tone="statusMeta.tone" :label="statusMeta.label" dot />
    </div>

    <div class="grid-2 top">
      <section class="card">
        <div class="card-hd">
          <h2>当前运行</h2>
          <span class="meta">{{ live.state?.data_mode ?? '—' }} · {{ live.state?.mode ?? '—' }}</span>
        </div>
        <dl class="rows card-bd tight">
          <div><dt>运行 ID</dt><dd class="mono">{{ runId || '—' }}</dd></div>
          <div><dt>仿真时刻</dt><dd class="mono">{{ fmtSimClock(live.state?.execution.sim_time_utc) }}</dd></div>
          <div><dt>站容量</dt><dd class="mono">{{ fmtKw(live.capacity) }} kW</dd></div>
          <div><dt>控制周期</dt><dd class="mono">{{ live.state?.snapshot.control_period_seconds ?? 300 }} 仿真秒</dd></div>
          <div><dt>边缘链路</dt><dd>{{ live.state?.edge_online ? '在线' : '离线' }}</dd></div>
          <div><dt>数据新鲜度</dt><dd>{{ live.state?.stale ? '心跳丢失（stale）' : '正常' }}</dd></div>
        </dl>
      </section>

      <section class="card">
        <div class="card-hd">
          <h2>策略</h2>
          <span class="meta">服务端配置</span>
        </div>
        <div class="card-bd tight">
          <div class="strat">
            <div>
              <p class="field-label">当前策略</p>
              <p class="sv mono">{{ live.health?.strategy ?? '—' }}</p>
            </div>
            <div>
              <p class="field-label">求解器</p>
              <p class="sv mono">{{ live.health?.solver ?? '—' }}</p>
            </div>
            <div>
              <p class="field-label">可用性</p>
              <p class="sv">
                <SeverityTag
                  :tone="live.health?.strategy_available === false ? 'danger' : 'ok'"
                  :label="live.health?.strategy_available === false ? '不可用' : '可用'"
                  dot
                />
              </p>
            </div>
          </div>
          <dl class="strat-extra">
            <div><dt>求解 p50</dt><dd class="mono">{{ fmtMs(fm?.solver_time_p50_ms) }}</dd></div>
            <div><dt>求解 p95</dt><dd class="mono">{{ fmtMs(fm?.solver_time_p95_ms) }}</dd></div>
            <div><dt>求解失败</dt><dd class="mono">{{ fm?.solver_failure_count ?? '—' }}</dd></div>
            <div><dt>降级次数</dt><dd class="mono">{{ fm?.fallback_count ?? '—' }}</dd></div>
          </dl>
          <p class="hint">
            策略与求解器由后端启动参数决定，前端没有切换接口。要换策略需改后端配置并重启服务 ——
            本期不做“选了没生效”的假开关。错误信息：
            <span class="mono">{{ live.health?.strategy_error ?? '无' }}</span>
          </p>
        </div>
      </section>
    </div>

    <section class="card">
      <div class="card-hd">
        <h2>运行控制</h2>
        <span class="meta">按钮旁写明后果</span>
      </div>
      <div class="acts">
        <div v-for="a in actions" :key="a.key" class="act" :class="{ danger: a.tone === 'danger' }">
          <div class="act-main">
            <p class="act-t">{{ a.title }}</p>
            <p class="act-d">{{ a.desc }}</p>
          </div>
          <div class="act-btn">
            <button
              class="btn"
              :class="a.tone"
              :disabled="a.disabled"
              @click="a.needConfirm ? (confirming = a.key) : a.run()"
            >
              {{ busy === a.key ? '请求中…' : a.label }}
            </button>
          </div>
          <div v-if="confirming === a.key" class="confirm">
            <p>确认{{ a.label }}？结束会重置仿真时钟，当前回放无法续接。</p>
            <button class="btn sm danger" :disabled="!!busy" @click="a.run()">确认{{ a.label }}</button>
            <button class="btn sm" @click="confirming = null">取消</button>
          </div>
        </div>
      </div>
      <p v-if="msg" class="msg" :class="msg.tone">{{ msg.text }}</p>
    </section>

    <div class="grid-2">
      <section class="card">
        <div class="card-hd">
          <h2>站点容量</h2>
          <span class="meta">当前 {{ fmtKw(live.capacity) }} kW</span>
        </div>
        <div class="card-bd">
          <p class="desc">
            调低容量后，下一控制周期策略会重新分配；不会中断正在进行的充电，但会压缩后续功率。
          </p>
          <div class="ctrl">
            <input
              v-model.number="capacityInput"
              type="number"
              min="10"
              max="200"
              step="1"
              class="input"
              aria-label="目标容量 kW"
            />
            <span class="unit">kW</span>
            <input
              v-model.number="capacityInput"
              type="range"
              min="10"
              max="200"
              step="1"
              class="range"
              aria-label="容量滑块"
            />
            <button
              class="btn primary"
              :disabled="!runId || !!busy || capacityInput === live.capacity"
              @click="run('cap', () => setCapacity(runId, capacityInput), `已请求容量调整为 ${capacityInput} kW`)"
            >
              {{ busy === 'cap' ? '下发中…' : '应用容量' }}
            </button>
          </div>
          <p class="hint">允许范围 10–200 kW。低于在场车辆需求之和时，策略会按优先级裁剪。</p>
        </div>
      </section>

      <section class="card">
        <div class="card-hd">
          <h2>断云注入</h2>
          <span class="meta">演练边缘接管</span>
        </div>
        <div class="card-bd">
          <p class="desc">
            让云端主动断开 N 仿真秒，期间由边缘节点用最后一份计划保底执行，模式显示为 FALLBACK；
            恢复后进入 RESYNC 对齐。用于演示降级链路，不是故障模拟。
          </p>
          <div class="ctrl">
            <select v-model.number="cloudSeconds" class="input select" aria-label="断云时长">
              <option :value="300">300 仿真秒（1 个控制周期）</option>
              <option :value="600">600 仿真秒（2 个周期）</option>
              <option :value="1800">1800 仿真秒（6 个周期）</option>
            </select>
            <button
              class="btn danger"
              :disabled="!runId || !isRunning || !!busy"
              @click="run('cloud', () => injectCloudLoss(runId, cloudSeconds), `已注入 ${cloudSeconds} 仿真秒断云`)"
            >
              {{ busy === 'cloud' ? '下发中…' : '注入断云' }}
            </button>
          </div>
          <p class="hint">仅运行中可用。断云期间顶部状态条的模式徽标会变为「边缘接管」。</p>
        </div>
      </section>
    </div>

    <section class="card">
      <div class="card-hd">
        <h2>本次会话的操作</h2>
        <span class="meta">仅记录本页点过的按钮，刷新即清空</span>
      </div>
      <ul v-if="log.length" class="loglist">
        <li v-for="(l, i) in log" :key="i" :class="l.tone">
          <span class="mono t">{{ l.at }}</span>
          <span class="txt">{{ l.text }}</span>
        </li>
      </ul>
      <p v-else class="logempty">
        尚未执行任何控制动作。本页没有一个按钮会在加载时自动触发 —— 这也是「页面只读」的具体含义。
      </p>
    </section>
  </div>
</template>

<style scoped>
.top {
  align-items: stretch;
}

.rows {
  display: flex;
  flex-direction: column;
  margin: 0;
  padding-top: 4px;
}

.rows > div {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  padding: 6px 0;
  border-bottom: 1px dashed #eff2f5;
}

.rows > div:last-child {
  border-bottom: none;
}

dt {
  font-size: 11.5px;
  color: var(--muted);
}

dd {
  margin: 0;
  font-size: 11.5px;
  color: var(--ink);
  text-align: right;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 64%;
  white-space: nowrap;
}

.strat {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
  padding: 4px 0 10px;
}

.sv {
  font-size: 14px;
  font-weight: 600;
  margin-top: 2px;
}

.strat-extra {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 18px;
  margin: 0 0 10px;
  padding-top: 4px;
  border-top: 1px solid var(--grid-line);
}

.strat-extra > div {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  padding: 5px 0;
  border-bottom: 1px dashed #eff2f5;
}

.strat-extra dt {
  font-size: 11px;
  color: var(--muted);
}

.strat-extra dd {
  margin: 0;
  font-size: 11.5px;
  color: var(--ink);
}

.hint {
  font-size: 10.5px;
  color: var(--muted);
  line-height: 1.65;
  border-top: 1px solid var(--grid-line);
  padding-top: 9px;
}

.acts {
  display: flex;
  flex-direction: column;
}

.act {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 18px;
  align-items: center;
  padding: 13px 16px;
  border-top: 1px solid var(--grid-line);
}

.act.danger {
  background: #fffcfc;
}

.act-t {
  font-size: 13px;
  font-weight: 600;
}

.act-d {
  font-size: 11.5px;
  color: var(--ink-2);
  margin-top: 2px;
  line-height: 1.65;
  max-width: 86ch;
}

.confirm {
  grid-column: 1 / -1;
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 9px 11px;
  background: var(--danger-bg);
  border: 1px solid #f2c9c9;
  border-radius: 8px;
}

.confirm p {
  flex: 1;
  font-size: 11.5px;
  color: #9f1c1c;
}

.msg {
  padding: 9px 16px 12px;
  font-size: 11.5px;
  border-top: 1px solid var(--grid-line);
}

.msg.ok {
  color: var(--brand);
}

.msg.danger {
  color: var(--danger);
}

.desc {
  font-size: 11.5px;
  color: var(--ink-2);
  line-height: 1.7;
  margin-bottom: 12px;
}

.ctrl {
  display: flex;
  align-items: center;
  gap: 10px;
}

.input {
  height: 32px;
  width: 88px;
  padding: 0 9px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--surface);
  font-family: var(--font-num);
  font-size: 12.5px;
}

.input.select {
  width: auto;
  flex: 1;
  font-family: var(--font-ui);
  cursor: pointer;
}

.unit {
  font-size: 11px;
  color: var(--muted);
  margin-left: -4px;
}

.range {
  flex: 1;
  accent-color: var(--brand);
  min-width: 80px;
}

.loglist {
  margin: 0;
  padding: 6px 16px 12px;
  list-style: none;
}

.loglist li {
  display: flex;
  align-items: baseline;
  gap: 12px;
  padding: 5px 0;
  border-bottom: 1px dashed #eff2f5;
  font-size: 11.5px;
}

.loglist li:last-child {
  border-bottom: none;
}

.loglist .t {
  font-size: 10.5px;
  color: var(--muted);
}

.loglist .txt {
  color: var(--ink-2);
}

.loglist li.danger .txt {
  color: var(--danger);
}

.logempty {
  padding: 14px 16px 18px;
  font-size: 11.5px;
  color: var(--muted);
  line-height: 1.7;
}

@media (max-width: 1280px) {
  .ctrl {
    flex-wrap: wrap;
  }
  .range {
    order: 3;
    flex-basis: 100%;
  }
}
</style>
