<script setup lang="ts">
import { computed, ref } from 'vue'
import { RouterLink } from 'vue-router'
import KpiCards from '@/components/KpiCards.vue'
import LoadGauge from '@/components/LoadGauge.vue'
import PowerChart from '@/components/PowerChart.vue'
import EventTimeline from '@/components/EventTimeline.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import EmptyState from '@/components/EmptyState.vue'
import RunProfile from '@/components/RunProfile.vue'
import { useMonitor } from '@/composables/useMonitor'
import { finishRun, pauseRun, startRun } from '@/api/endpoints'
import { describeError } from '@/api/http'
import { fmtInt, fmtKw, sessionShort } from '@/utils/format'
import { effectiveState } from '@/utils/slots'
import { buildProfile } from '@/utils/profile'

const live = useMonitor()
const actionNote = ref('')
const acting = ref<string | null>(null)

const formal = computed(() => live.metrics?.formal_metrics ?? null)
/** 还没有会话离场时，满意度是 0/0，不能显示成 0.0% 误导 */
const settled = computed(() => (live.metrics?.closed_session_count ?? 0) > 0)
const satisfaction = computed(() =>
  settled.value ? (formal.value?.satisfaction_percent ?? null) : null,
)
const unmet = computed(() => (settled.value ? (formal.value?.total_unmet_kwh ?? null) : null))

const vehicles = computed(() => live.state?.snapshot.vehicles.length ?? 0)
const capacity = computed(() => live.capacity)

const errorText = computed(() => live.stateError)

async function act(kind: 'start' | 'pause' | 'resume' | 'finish') {
  acting.value = kind
  actionNote.value = ''
  try {
    const runId = live.state?.run_id
    if (kind === 'start') await startRun()
    else if (kind === 'pause' && runId) await pauseRun(runId, false)
    else if (kind === 'resume' && runId) await pauseRun(runId, true)
    else if (kind === 'finish' && runId) await finishRun(runId)
    actionNote.value =
      kind === 'start'
        ? '已请求开始回放'
        : kind === 'finish'
          ? '已请求结束，仿真时钟将重置'
          : kind === 'resume'
            ? '已请求继续'
            : '已请求暂停'
    await live.refreshAll(true)
  } catch (e) {
    actionNote.value = describeError(e)
  } finally {
    acting.value = null
  }
}

const PHASE: Record<string, string> = {
  running: '回放中',
  started: '回放中',
  paused: '已暂停',
  finished: '已结束',
  idle: '未开始',
}
const phaseText = computed(() => PHASE[live.state?.status ?? ''] ?? live.state?.status ?? '—')

/** 运行画像：6 张图的全部数据源，只在 series / state / events 变化时重算 */
const profileVehicles = computed(() =>
  (live.state?.snapshot.vehicles ?? []).map((v) => {
    const st = effectiveState(v, live.actualPowerMap.get(v.session_id) ?? 0)
    return st === v.state ? v : { ...v, state: st }
  }),
)

const profile = computed(() =>
  buildProfile({
    series: live.series,
    vehicles: profileVehicles.value,
    capacity: capacity.value,
    events: live.events,
    short: sessionShort,
    // 已结算口径：单台榜只能给在场，总量和 P90 用 /metrics 的结算数字兜住
    settled: {
      closed: live.metrics?.closed_session_count ?? 0,
      active: live.metrics?.active_session_count ?? 0,
      unsettled: live.metrics?.unsettled_session_count ?? 0,
      totalUnmet: live.metrics?.formal_metrics?.total_unmet_kwh ?? null,
      p90Unmet: live.metrics?.formal_metrics?.p90_unmet_kwh ?? null,
      eligible: live.metrics?.formal_metrics?.eligible_session_count ?? null,
    },
  }),
)

/** 用执行点做三个事实统计：峰值、贴容量时长占比、零功率时长占比 */
const insight = computed(() => {
  const pts = live.series
  if (!pts.length) return null
  const cap = capacity.value || 60
  const peak = Math.max(...pts.map((p) => p.site_power_kw))
  const peakVeh = Math.max(...pts.map((p) => p.vehicles.length))
  const atCap = (pts.filter((p) => p.site_power_kw >= cap * 0.995).length / pts.length) * 100
  const zero = (pts.filter((p) => p.site_power_kw < 0.05).length / pts.length) * 100
  return { peak, peakVeh, atCap, zero, n: pts.length }
})
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <p class="eyebrow">状态 · 负荷 · 功率</p>
        <h1>总览大屏</h1>
        <p class="lede">
          站容量 {{ fmtKw(capacity) }} kW、20 个车位、单车 7 kW 上限。所有读数来自设备执行回执，不是策略计划值。
        </p>
      </div>

      <div class="quick">
        <div class="qbtns">
          <button class="btn primary" :disabled="!!acting || live.isRunning" @click="act('start')">
            {{ acting === 'start' ? '请求中…' : '开始运行' }}
          </button>
          <button
            v-if="!live.isRunning || live.state?.status === 'paused'"
            class="btn"
            :disabled="!!acting || !live.hasRun"
            @click="act('resume')"
          >
            继续
          </button>
          <button
            v-else
            class="btn"
            :disabled="!!acting || !live.hasRun"
            @click="act('pause')"
          >
            暂停
          </button>
          <button class="btn danger" :disabled="!!acting || !live.hasRun" @click="act('finish')">
            结束
          </button>
        </div>
        <p class="qnote">
          开始会从首条会话重放；结束会<b>重置仿真时钟</b>。<RouterLink to="/settings">更多控制在运行配置 →</RouterLink>
        </p>
        <p v-if="actionNote" class="qmsg">{{ actionNote }}</p>
      </div>
    </div>

    <ErrorBanner
      v-if="errorText"
      :message="errorText"
      :at="live.lastOkAt"
      detail="页面保留最后一次成功快照，标注为「快照（非实时）」"
      @retry="live.refreshAll(true)"
    />

    <EmptyState v-if="!live.hasRun" kind="no-run" title="尚未开始运行" hint="点击右上「开始运行」后，这里会出现实时负荷、在充车辆与功率曲线。">
      <template #action>
        <button class="btn primary" @click="act('start')">开始运行</button>
      </template>
    </EmptyState>

    <template v-else>
      <KpiCards
        :power="live.sitePower"
        :capacity="capacity"
        :charging="live.chargingCount"
        :vehicles="vehicles"
        :satisfaction="satisfaction"
        :unmet="unmet"
        :switching="live.planSwitching"
        :loading="!live.state"
      />

      <div class="grid-2">
        <section class="card">
          <LoadGauge
            :power="live.sitePower"
            :capacity="capacity"
            :charging="live.chargingCount"
            :vehicles="vehicles"
            :switching="live.planSwitching"
            :phase="live.state?.status"
          />
        </section>

        <section class="card chart-card">
          <div class="card-hd">
            <h2>站点功率与在充车辆</h2>
            <div class="row">
              <span class="meta">
                {{ live.series.length }} 点 · 已降采样
              </span>
              <button class="btn sm" :disabled="live.seriesLoading" @click="live.loadSeries(true)">
                {{ live.seriesLoading ? '拉取中' : '刷新曲线' }}
              </button>
            </div>
          </div>
          <div class="card-bd tight">
            <PowerChart
              :points="live.series"
              :capacity="capacity"
              :loading="live.seriesLoading"
              :height="268"
            />
          </div>
          <p class="chart-note">
            两阶段 LP 在时间宽裕时会主动推迟充电 —— <b>总功率为 0 属正常调度结果</b>，不是数据丢失。
          </p>
        </section>
      </div>

      <section v-if="insight" class="card facts">
        <div class="facts-hd">
          <h2>本次运行判读</h2>
          <span class="meta">基于 {{ insight.n }} 个执行点 · 每点一个控制周期</span>
        </div>
        <div class="facts-body">
          <div class="fact">
            <p class="field-label">峰值负荷</p>
            <p class="v"><b class="mono">{{ fmtKw(insight.peak) }}</b><i>kW</i></p>
            <p class="n">容量 {{ fmtKw(capacity) }} kW 的 {{ ((insight.peak / capacity) * 100).toFixed(0) }}%</p>
          </div>
          <div class="fact">
            <p class="field-label">峰值同时在充</p>
            <p class="v"><b class="mono">{{ insight.peakVeh }}</b><i>辆</i></p>
            <p class="n">同期会话峰值 · 含排队车辆</p>
          </div>
          <div class="fact">
            <p class="field-label">贴近容量时长</p>
            <p class="v"><b class="mono">{{ insight.atCap.toFixed(1) }}</b><i>%</i></p>
            <p class="n">执行点落在 99.5% 容量以上</p>
          </div>
          <div class="fact">
            <p class="field-label">零功率时长</p>
            <p class="v"><b class="mono">{{ insight.zero.toFixed(1) }}</b><i>%</i></p>
            <p class="n">LP 主动推迟，不代表停机</p>
          </div>
        </div>
      </section>

      <RunProfile :profile="profile" :capacity="capacity" />

      <div class="bottom">
        <section class="card">
          <div class="card-hd">
            <h2>最近事件</h2>
            <RouterLink class="meta link" to="/events">全部事件 →</RouterLink>
          </div>
          <div class="card-bd tight">
            <EventTimeline :payload="live.events" :loading="!live.events" :limit="5" />
          </div>
        </section>

        <section class="card">
          <div class="card-hd"><h2>运行摘要</h2></div>
          <dl class="summary card-bd tight">
            <div class="srow">
              <dt>运行 ID</dt>
              <dd class="mono">{{ live.state?.run_id.slice(0, 12) }}</dd>
            </div>
            <div class="srow">
              <dt>运行状态</dt>
              <dd>{{ phaseText }}</dd>
            </div>
            <div class="srow">
              <dt>数据模式</dt>
              <dd>{{ live.state?.data_mode }} · {{ live.state?.mode }}</dd>
            </div>
            <div class="srow">
              <dt>策略 / 求解器</dt>
              <dd class="mono">
                {{ live.health?.strategy ?? '—' }} / {{ live.health?.solver ?? '—' }}
              </dd>
            </div>
            <div class="srow">
              <dt>计划版本</dt>
              <dd class="mono">v{{ fmtInt(live.state?.execution.plan_version) }}</dd>
            </div>
            <div class="srow">
              <dt>执行序号</dt>
              <dd class="mono">#{{ fmtInt(live.state?.execution.execution_seq) }}</dd>
            </div>
            <div class="srow">
              <dt>日志游标</dt>
              <dd class="mono">{{ fmtInt(live.state?.journal_through_seq) }}</dd>
            </div>
            <div class="srow">
              <dt>控制周期</dt>
              <dd class="mono">{{ live.state?.snapshot.control_period_seconds ?? 300 }} 仿真秒</dd>
            </div>
          </dl>
          <p class="src-note">
            数据源 ACN-Data 官方历史会话，按真实到离站时刻回放；页面只读，刷新不会启动仿真。
          </p>
        </section>
      </div>
    </template>
  </div>
</template>

<style scoped>
.quick {
  text-align: right;
}

.qbtns {
  display: flex;
  gap: 8px;
  justify-content: flex-end;
}

.qnote {
  margin-top: 7px;
  font-size: 10.5px;
  color: var(--muted);
  line-height: 1.6;
}

.qnote b {
  color: var(--danger);
  font-weight: 600;
}

.qnote a {
  color: var(--brand);
}

.qmsg {
  margin-top: 4px;
  font-size: 11px;
  color: var(--brand);
}

.chart-card {
  display: flex;
  flex-direction: column;
}

.chart-note {
  padding: 0 16px 12px;
  font-size: 10.5px;
  color: var(--muted);
  line-height: 1.6;
}

.chart-note b {
  color: var(--ink-2);
  font-weight: 600;
}

.meta.link {
  color: var(--brand);
  cursor: pointer;
}

.facts {
  padding-bottom: 4px;
}

.facts-hd {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 16px 10px;
  border-bottom: 1px solid var(--grid-line);
}

.facts-hd h2 {
  font-size: var(--fs-title);
  font-weight: 650;
}

.facts-body {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
}

.fact {
  padding: 11px 16px 13px;
  border-right: 1px solid var(--grid-line);
}

.fact:last-child {
  border-right: none;
}

.fact .v {
  display: flex;
  align-items: baseline;
  gap: 5px;
  margin-top: 2px;
}

.fact .v b {
  font-size: 20px;
  font-weight: 600;
  letter-spacing: -0.02em;
}

.fact .v i {
  font-style: normal;
  font-size: 10px;
  color: var(--muted);
}

.fact .n {
  font-size: 10.5px;
  color: var(--muted);
  margin-top: 1px;
}

.bottom {
  display: grid;
  grid-template-columns: minmax(0, 1.62fr) minmax(0, 1fr);
  gap: var(--space-3);
  align-items: stretch;
}

.summary {
  display: flex;
  flex-direction: column;
  margin: 0;
  padding-top: 8px;
}

.srow {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  padding: 6px 0;
  border-bottom: 1px dashed #eff2f5;
}

.srow:last-of-type {
  border-bottom: none;
}

dt {
  font-size: 11.5px;
  color: var(--muted);
}

dd {
  margin: 0;
  font-size: 12px;
  color: var(--ink);
  text-align: right;
}

.src-note {
  padding: 10px 16px 14px;
  font-size: 10.5px;
  color: var(--muted);
  line-height: 1.6;
  border-top: 1px solid var(--grid-line);
}

@media (max-width: 1240px) {
  .bottom {
    grid-template-columns: 1fr;
  }
  .facts-body {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
