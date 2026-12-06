<script setup lang="ts">
/**
 * 场景编辑（自由仿真）。
 * 核心逻辑移植自 D:\ev-charge-c2\ui\free_scenario.py；均分与 EDF 前端本地求解，
 * 滚动 LP 必须问后端（POST /api/scenario/plan），接口没就绪就如实标「暂未开启」。
 * 场景只活在这个组件里：刷新即清空，不写后端、不产生 run。
 */
import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import BayView from '@/components/BayView.vue'
import ScenarioDetail from '@/components/ScenarioDetail.vue'
import { loadScene } from '@/scene/loader'
import type { SceneModel } from '@/scene/scene'
import { BAY_COUNT, layoutBays, type BayOccupant } from '@/utils/bays'
import {
  STATUS_META,
  STRATEGY_LABEL,
  Scenario,
  statusOf,
  type ScenarioVehicle,
  type Strategy,
} from '@/utils/scenario'
import { scenarioPlan } from '@/api/endpoints'
import { describeError } from '@/api/http'
import { fmtKw, fmtKwh, fmtPctDown } from '@/utils/format'

const TZ = 'Asia/Shanghai'
const clockFmt = new Intl.DateTimeFormat('zh-CN', {
  timeZone: TZ,
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
})
const dateFmt = new Intl.DateTimeFormat('zh-CN', {
  timeZone: TZ,
  month: '2-digit',
  day: '2-digit',
})
const hhmm = (ms: number) => clockFmt.format(new Date(ms))

const model = shallowRef<SceneModel | null>(null)
const sim = shallowRef<Scenario | null>(null)
const cars = ref<ScenarioVehicle[]>([])
const nowMs = ref(Date.now())
const running = ref(false)
const busy = ref(false)
const error = ref<string | null>(null)
const selected = ref<string | null>(null)

/* ---------------- 设置 ---------------- */
const capacity = ref(60)
const strategy = ref<Strategy>('equal_share')
const capacityInput = ref(60)
const pendingStrategy = ref<Strategy>('equal_share')
const applying = ref(false)

const dirty = computed(
  () => capacityInput.value !== capacity.value || pendingStrategy.value !== strategy.value,
)

/* ---------------- 滚动 LP 可用性 ---------------- */
const lpState = ref<'unknown' | 'checking' | 'ready' | 'unavailable'>('unknown')

async function probeLp() {
  if (lpState.value === 'checking') return
  lpState.value = 'checking'
  try {
    const res = await scenarioPlan({
      capacity_kw: capacity.value,
      strategy: 'rolling_lp',
      step_seconds: 60,
      vehicles: [],
    })
    const ok = !!res && typeof res.plan === 'object' && res.plan !== null
    lpState.value = ok ? 'ready' : 'unavailable'
  } catch {
    lpState.value = 'unavailable'
  }
}

/** 交给仿真核心的后端求解器；失败直接抛，绝不在前端兜底成均分 */
async function backendPlanner(
  vehicles: { session_id: string; remaining_kwh: number; steps_left: number; max_power_kw: number; state: string }[],
  cap: number,
  strat: Strategy,
) {
  const res = await scenarioPlan({
    capacity_kw: cap,
    strategy: strat,
    step_seconds: 60,
    vehicles,
  })
  if (!res || typeof res.plan !== 'object' || res.plan === null) {
    throw new Error('求解接口返回格式不符')
  }
  return res.plan
}

/* ---------------- 仿真控制 ---------------- */
let timer: number | null = null

const startTime = () => {
  const d = new Date()
  d.setSeconds(0, 0)
  return d.getTime()
}

function refresh() {
  const s = sim.value
  if (!s) return
  const snap = s.snapshot()
  nowMs.value = snap.now
  cars.value = snap.vehicles
  if (selected.value && !snap.vehicles.some((v) => v.name === selected.value)) {
    selected.value = null
  }
}

function ensureSim() {
  if (sim.value) return sim.value
  const s = new Scenario(startTime(), capacity.value, backendPlanner)
  s.strategy = strategy.value
  sim.value = s
  return s
}

async function applySettings() {
  const s = ensureSim()
  applying.value = true
  error.value = null
  try {
    const cap = Math.max(0, Math.min(400, Number(capacityInput.value) || 0))
    capacity.value = cap
    strategy.value = pendingStrategy.value
    await s.configure(cap, pendingStrategy.value)
    refresh()
  } catch (e) {
    error.value = `重算失败：${describeError(e)}`
  } finally {
    applying.value = false
  }
}

async function chooseStrategy(next: Strategy) {
  if (applying.value) return
  if (next === strategy.value && next === pendingStrategy.value) return
  pendingStrategy.value = next
  // 策略改动不需要二次确认：直接重算，避免「分段控件显示新策略、状态栏还是旧策略」。
  await applySettings()
}

async function addVehicle() {
  const s = ensureSim()
  const f = form.value
  const arrival = Math.max(0, Math.round(Number(f.arrival) || 0))
  const stay = Math.max(1, Math.round(Number(f.stay) || 0))
  const target = Math.max(0.5, Number(f.target) || 0)
  const limit = Math.max(0.5, Math.min(7, Number(f.limit) || 0))
  s.add(arrival, stay, target, limit)
  error.value = null
  try {
    await s.replan()
    refresh()
    selected.value = cars.value[cars.value.length - 1]?.name ?? selected.value
  } catch (e) {
    error.value = `求解失败：${describeError(e)}`
  }
}

async function stepOnce() {
  const s = sim.value
  if (!s || busy.value) return
  busy.value = true
  error.value = null
  try {
    await s.advance()
    refresh()
  } catch (e) {
    running.value = false
    stopTimer()
    error.value = `推进失败，已暂停：${describeError(e)}`
  } finally {
    busy.value = false
  }
}

function stopTimer() {
  if (timer) window.clearInterval(timer)
  timer = null
}

function start() {
  if (running.value) return
  ensureSim()
  running.value = true
  void stepOnce()
  timer = window.setInterval(() => {
    if (!document.hidden) void stepOnce()
  }, 1000)
}

function pause() {
  running.value = false
  stopTimer()
}

async function leave(name: string) {
  const s = sim.value
  if (!s) return
  if (!s.leave(name)) return
  try {
    await s.replan()
    refresh()
  } catch (e) {
    error.value = `重算失败：${describeError(e)}`
  }
}

/* ---------------- 车辆表单 ---------------- */
const form = ref({ arrival: 0, stay: 60, target: 20, limit: 7 })

/* ---------------- 展示 ---------------- */
const status = (v: ScenarioVehicle) => statusOf(v, nowMs.value)

const cells = computed(() => {
  const occ = new Map<number, BayOccupant>()
  for (const v of cars.value) {
    if (v.bay == null) continue
    const meta = STATUS_META[status(v)]
    occ.set(v.bay + 1, {
      id: v.name,
      state: meta.vehicleState,
      power: v.power,
      pct: v.target > 0 ? (v.delivered / v.target) * 100 : 0,
      short: v.name,
    })
  }
  return layoutBays(occ)
})

const selectedVehicle = computed(
  () => cars.value.find((v) => v.name === selected.value) ?? null,
)
const selectedBay = computed(() =>
  selectedVehicle.value?.bay == null ? null : selectedVehicle.value.bay + 1,
)

const occupied = computed(() => cars.value.filter((v) => v.bay != null).length)
const outside = computed(() => cars.value.filter((v) => status(v) === 'outside').length)
const arrivalPending = computed(() => cars.value.filter((v) => status(v) === 'arriving').length)
const runningPower = computed(() => cars.value.reduce((s, v) => s + v.power, 0))

const rows = computed(() =>
  [...cars.value].sort((a, b) => a.arrival - b.arrival || a.name.localeCompare(b.name)),
)

const simDate = computed(() => dateFmt.format(new Date(nowMs.value)))

function selectByBay(bay: number) {
  const v = cars.value.find((x) => x.bay === bay - 1)
  if (v) selected.value = v.name
}

const bayNote =
  '车位由仿真按「先到先得」分配：到点的车按到达顺序占用 0–19 号车位，离站即释放。3D 与 2D 用的是同一份分配结果。'

onMounted(async () => {
  ensureSim()
  refresh()
  try {
    model.value = await loadScene()
  } catch {
    model.value = null
  }
  void probeLp()
})

onBeforeUnmount(() => {
  stopTimer()
})
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <p class="eyebrow">自由仿真 · 本机会话</p>
        <h1>场景编辑</h1>
        <p class="lede">
          自己造车辆、选策略、看功率怎么分。均分与最早离站优先在前端就地求解，滚动 LP 交后端求解；
          这里的车和 ACN 回放无关，也不产生运行记录。
        </p>
      </div>

      <div class="ctrl">
        <div class="row">
          <button class="btn primary" :disabled="running" @click="start">
            {{ running ? '仿真中…' : '开始仿真' }}
          </button>
          <button class="btn" :disabled="!running" @click="pause">暂停</button>
          <button class="btn" :disabled="running || busy || !cars.length" @click="stepOnce">
            推进 1 分钟
          </button>
        </div>
        <p class="cnote">
          开始后<b>每 1 秒推进 1 分钟</b>仿真时间；暂停不改变已交付电量。刷新页面会清空整个场景。
        </p>
      </div>
    </div>

    <p v-if="error" class="err">{{ error }}</p>

    <div class="strip">
      <div class="s time">
        <span class="field-label">仿真时间（北京时间）</span>
        <b class="mono">{{ simDate }} {{ hhmm(nowMs) }}</b>
      </div>
      <div class="s">
        <span class="field-label">策略</span>
        <b class="txt">{{ STRATEGY_LABEL[strategy] }}</b>
      </div>
      <div class="s">
        <span class="field-label">车位占用</span>
        <b class="mono">{{ occupied }}</b><i>/ {{ BAY_COUNT }}</i>
      </div>
      <div class="s">
        <span class="field-label">场外排队</span>
        <b class="mono info">{{ outside }}</b><i>辆</i>
        <span v-if="arrivalPending" class="pending">另有 {{ arrivalPending }} 辆未到点</span>
      </div>
      <span class="spacer"></span>
      <div class="s">
        <span class="field-label">实际输出 / 容量</span>
        <b class="mono">{{ fmtKw(runningPower) }}</b><i>/ {{ fmtKw(capacity) }} kW</i>
      </div>
    </div>

    <div class="layout">
      <section class="card">
        <div class="card-hd">
          <h2>车位视图</h2>
          <span class="meta">仿真车辆 · 与站级页同一套组件</span>
        </div>
        <div class="card-bd">
          <BayView
            :cells="cells"
            :selected="selectedBay"
            :model="model"
            :note="bayNote"
            :height="470"
            @select="selectByBay"
          />
        </div>
      </section>

      <ScenarioDetail :vehicle="selectedVehicle" :now="nowMs" @leave="leave" />
    </div>

    <div class="bottom">
      <section class="card">
        <div class="card-hd">
          <h2>车辆清单</h2>
          <span class="meta">{{ rows.length }} 辆 · 按到达时刻排序</span>
        </div>
        <div class="card-bd tight">
          <table class="tbl">
            <thead>
              <tr>
                <th style="width: 62px">车号</th>
                <th style="width: 96px">状态</th>
                <th style="width: 74px" class="tr">功率</th>
                <th style="width: 118px" class="tr">已交付 / 目标</th>
                <th style="width: 86px" class="tr">进度</th>
                <th style="width: 52px">车位</th>
                <th>到 / 离</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="v in rows"
                :key="v.name"
                class="pick"
                :class="{ on: v.name === selected }"
                @click="selected = v.name"
              >
                <td class="mono strong">{{ v.name }}</td>
                <td>
                  <span class="st" :style="{ color: STATUS_META[status(v)].color }">
                    <i :style="{ background: STATUS_META[status(v)].color }" aria-hidden="true"></i>
                    {{ STATUS_META[status(v)].label }}
                  </span>
                </td>
                <td class="tr mono">{{ fmtKw(v.power) }}</td>
                <td class="tr mono">
                  {{ fmtKwh(v.delivered) }} <span class="sep">/</span> {{ fmtKw(v.target) }}
                </td>
                <td class="tr mono">
                  {{ fmtPctDown(v.target > 0 ? (v.delivered / v.target) * 100 : 0) }}%
                </td>
                <td class="mono">
                  {{ v.bay == null ? '—' : `P${String(v.bay + 1).padStart(2, '0')}` }}
                </td>
                <td class="mono times">{{ hhmm(v.arrival) }} → {{ hhmm(v.departure) }}</td>
              </tr>
              <tr v-if="!rows.length">
                <td colspan="7" class="blank">还没有车辆。用右侧「添加车辆」造第一辆，或者直接按「开始仿真」看空场景。</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <aside class="side">
        <section class="card">
          <div class="card-hd">
            <h2>添加车辆</h2>
            <span class="meta">到达时间相对当前仿真时刻</span>
          </div>
          <div class="card-bd form">
            <label>
              <span class="field-label">到达偏移</span>
              <span class="inp"><input v-model.number="form.arrival" type="number" min="0" step="5" /><i>分钟</i></span>
            </label>
            <label>
              <span class="field-label">停留时长</span>
              <span class="inp"><input v-model.number="form.stay" type="number" min="1" step="10" /><i>分钟</i></span>
            </label>
            <label>
              <span class="field-label">目标电量</span>
              <span class="inp"><input v-model.number="form.target" type="number" min="0.5" step="1" /><i>kWh</i></span>
            </label>
            <label>
              <span class="field-label">功率上限</span>
              <span class="inp"><input v-model.number="form.limit" type="number" min="0.5" max="7" step="0.5" /><i>kW</i></span>
            </label>
          </div>
          <div class="card-ft">
            <button class="btn primary wide" @click="addVehicle">添加一辆车</button>
            <p class="hint">新车辆立刻参与下一次分配；到达偏移为 0 表示「现在就到」。</p>
          </div>
        </section>

        <section class="card">
          <div class="card-hd">
            <h2>站点设置</h2>
            <span class="meta">策略点选即生效 · 容量改动按「应用设置」</span>
          </div>
          <div class="card-bd setblock">
            <div class="setrow">
              <span class="field-label">站容量</span>
              <span class="inp"><input v-model.number="capacityInput" type="number" min="0" max="400" step="10" /><i>kW</i></span>
            </div>
            <div class="sethr"></div>
            <p class="field-label">策略</p>
            <div class="seg" role="group" aria-label="策略">
              <button
                v-for="k in (['equal_share', 'edf'] as Strategy[])"
                :key="k"
                type="button"
                :aria-pressed="strategy === k"
                @click="chooseStrategy(k)"
              >
                {{ STRATEGY_LABEL[k] }}
              </button>
              <button
                type="button"
                class="lp"
                :aria-pressed="strategy === 'rolling_lp'"
                :disabled="lpState !== 'ready'"
                :title="
                  lpState === 'ready'
                    ? '由后端 POST /api/scenario/plan 求解'
                    : '需后端求解，暂未开放'
                "
                @click="chooseStrategy('rolling_lp')"
              >
                {{ STRATEGY_LABEL.rolling_lp }}
              </button>
            </div>
            <p class="lphint">
              <template v-if="lpState === 'ready'">滚动 LP 走 <code>POST /api/scenario/plan</code>，每一步都要等后端返回。</template>
              <template v-else-if="lpState === 'checking'">正在检测求解接口…</template>
              <template v-else>
                滚动 LP 需后端求解，<b>暂未开放</b>：不在前端实现线性规划，也不会退回均分。
                <button class="mini" @click="probeLp">重新检测</button>
              </template>
            </p>
          </div>
          <div class="card-ft apply">
            <button class="btn primary wide" :disabled="applying || !dirty" @click="applySettings">
              {{ applying ? '重算中…' : dirty ? '应用设置' : '设置已生效' }}
            </button>
            <p class="hint">改容量或策略会立刻重算在站车辆功率，已交付电量保持不变。</p>
          </div>
        </section>
      </aside>
    </div>

    <p class="foot">
      场景只保存在当前浏览器会话（刷新清空），不写入后端，也不产生运行记录。车位分配、状态流转与功率积分
      逐行对照 <code>free_scenario.py</code>：每 60 仿真秒一个控制周期，边界在到达 / 离站 / 充满处切分。
    </p>
  </div>
</template>

<style scoped>
.ctrl {
  text-align: right;
}

.ctrl .row {
  display: flex;
  gap: 8px;
  justify-content: flex-end;
}

.cnote {
  margin-top: 7px;
  font-size: 10.5px;
  color: var(--muted);
  line-height: 1.6;
}

.cnote b {
  color: var(--ink-2);
}

.err {
  font-size: 11.5px;
  color: #b91c1c;
  background: var(--danger-bg);
  border: 1px solid #f2c9c9;
  border-radius: 8px;
  padding: 7px 11px;
}

.strip {
  display: flex;
  align-items: baseline;
  gap: 24px;
  padding: 11px 16px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  flex-wrap: wrap;
}

.s {
  display: flex;
  align-items: baseline;
  gap: 5px;
}

.s b {
  font-size: 16px;
  font-weight: 600;
  letter-spacing: -0.02em;
}

.s b.txt {
  font-size: 14px;
}

.s b.info {
  color: #1d4ed8;
}

.s i {
  font-style: normal;
  font-size: 10px;
  color: var(--muted);
}

.pending {
  font-size: 10px;
  color: var(--muted);
  margin-left: 4px;
}

.layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 330px;
  gap: var(--space-3);
  align-items: start;
}

.bottom {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 340px;
  gap: var(--space-3);
  align-items: start;
}

.side {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  min-width: 0;
}

.pick {
  cursor: pointer;
}

.pick.on td {
  background: var(--brand-tint);
}

.st {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11.5px;
}

.st i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
}

.sep {
  color: #c3ccd6;
}

.times {
  color: var(--ink-2);
}

.blank {
  color: var(--muted);
  font-size: 11.5px;
  white-space: normal;
  padding: 18px 10px;
}

.form {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 9px 12px;
}

.form label {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.inp {
  display: flex;
  align-items: baseline;
  gap: 4px;
}

.inp input {
  flex: 1 1 auto;
  width: auto;
  min-width: 0;
  height: 28px;
  padding: 0 7px;
  border: 1px solid var(--border);
  border-radius: 6px;
  background: #fcfdfd;
  font-family: var(--font-num);
  font-size: 12px;
  color: var(--ink);
}

.inp input:focus {
  outline: none;
  border-color: var(--brand);
  box-shadow: 0 0 0 2px rgba(14, 92, 87, 0.1);
}

.inp i {
  font-style: normal;
  font-size: 9.5px;
  color: var(--muted);
  flex: none;
}

.card-ft {
  padding: 0 16px 14px;
}

.wide {
  width: 100%;
}

.hint {
  margin-top: 6px;
  font-size: 10px;
  color: var(--muted);
  line-height: 1.55;
}

.setblock {
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.setrow {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.setrow .inp {
  width: 120px;
}

.sethr {
  height: 1px;
  background: var(--grid-line);
}

.seg {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 3px;
  padding: 3px;
  background: #eef1f4;
  border-radius: 8px;
}

.seg button {
  height: 26px;
  border: none;
  border-radius: 6px;
  background: transparent;
  font-size: 11px;
  color: var(--ink-2);
  cursor: pointer;
  white-space: nowrap;
}

.seg button[aria-pressed='true'] {
  background: var(--surface);
  color: var(--ink);
  font-weight: 600;
  box-shadow: var(--shadow-1);
}

.seg button:disabled {
  color: #b3bcc7;
  cursor: not-allowed;
}

.lphint {
  font-size: 10px;
  color: var(--muted);
  line-height: 1.6;
}

.lphint b {
  color: #a55c05;
}

.lphint code {
  font-family: var(--font-num);
  font-size: 9.5px;
  background: #f4f6f8;
  padding: 0 3px;
  border-radius: 3px;
}

.mini {
  border: none;
  background: none;
  padding: 0;
  font-size: 10px;
  color: var(--brand);
  cursor: pointer;
  text-decoration: underline;
}

.foot {
  font-size: 10.5px;
  color: var(--muted);
  line-height: 1.7;
}

.foot code {
  font-family: var(--font-num);
  font-size: 10px;
}

@media (max-width: 1440px) {
  .layout {
    grid-template-columns: minmax(0, 1fr) 300px;
  }
  .bottom {
    grid-template-columns: minmax(0, 1fr) 320px;
  }
}

@media (max-width: 1240px) {
  .layout,
  .bottom {
    grid-template-columns: 1fr;
  }
}
</style>
