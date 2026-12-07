import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { getEvents, getHealth, getMetrics, getSeries, getState } from '@/api/endpoints'
import { describeError } from '@/api/http'
import type {
  EventsPayload,
  Health,
  Metrics,
  SeriesPoint,
  StatePayload,
} from '@/api/types'

const POLL_MS = 1500
const HEALTH_MS = 10000
const SERIES_TTL_MS = 30000

/**
 * 实时数据中枢。
 * 轮询只在 attach() 之后进行 —— /、/station、/allocation 三个页面挂载时 attach，离开 detach。
 * document.hidden 时整体暂停，回到前台立即补一次，不做整页刷新。
 */
export const useLiveStore = defineStore('live', () => {
  const health = ref<Health | null>(null)
  const state = ref<StatePayload | null>(null)
  const metrics = ref<Metrics | null>(null)
  const events = ref<EventsPayload | null>(null)

  const series = ref<SeriesPoint[]>([])
  const seriesLoading = ref(false)
  const seriesError = ref<string | null>(null)
  const seriesAt = ref<number>(0)
  const seriesRunId = ref<string | null>(null)

  /** 计划切换瞬间沿用上一非空功率，避免把 0 kW 当成真实读数 */
  const heldPower = ref<number | null>(null)
  const heldPowerAt = ref<string | null>(null)

  const stateError = ref<string | null>(null)
  const stateErrorAt = ref<number | null>(null)
  const lastOkAt = ref<number | null>(null)
  const busy = ref<string | null>(null)

  let timer: number | null = null
  let healthTimer: number | null = null
  let attached = 0

  const ACTIVE_STATUS = new Set(['started', 'resumed', 'running', 'resuming'])
  const isActiveRun = computed(() => ACTIVE_STATUS.has(state.value?.status ?? ''))

  const planSwitching = computed(
    () => isActiveRun.value && state.value?.execution.command_id === null,
  )

  const sitePower = computed<number | null>(() => {
    const s = state.value
    if (!s) return null
    const ex = s.execution
    if (ex.command_id !== null) return ex.site_power_kw
    // 只有“运行中且计划切换”才沿用旧值；已结束的运行 0 kW 就是 0
    if (!isActiveRun.value) return ex.site_power_kw
    return heldPower.value
  })

  const capacity = computed(() => state.value?.execution.capacity_kw ?? 60)

  const activeVehicles = computed(() => state.value?.snapshot.vehicles ?? [])
  /**
   * “在充”以执行回执的实际功率为准：snapshot 是决策时刻的状态，
   * execution 是设备实际执行结果，两者可能相差一个控制周期。
   */
  const chargingCount = computed(() => {
    const exec = state.value?.execution.vehicles ?? []
    const powered = exec.filter((v) => v.actual_power_kw > 0.001).length
    if (powered > 0) return powered
    return activeVehicles.value.filter((v) => v.state === 'CHARGING').length
  })

  /** 后端把设备侧实际功率按 session 给出，UI 用这份数据而不是策略计划值 */
  const actualPowerMap = computed(() => {
    const m = new Map<string, number>()
    for (const v of state.value?.execution.vehicles ?? []) m.set(v.session_id, v.actual_power_kw)
    return m
  })

  const isRunning = computed(() =>
    ['running', 'started', 'resuming', 'paused'].includes(state.value?.status ?? ''),
  )
  const hasRun = computed(() => Boolean(state.value?.run_id))
  const isMock = computed(() => state.value?.data_mode === 'mock' || health.value?.data_mode === 'mock')

  function absorbState(next: StatePayload) {
    const ex = next.execution
    // 只接受非切换期的真实读数作为“沿用值”
    if (ex.command_id !== null) {
      heldPower.value = ex.site_power_kw
      heldPowerAt.value = ex.sim_time_utc
    }
    state.value = next
    lastOkAt.value = Date.now()
    stateError.value = null
    appendPoint({
      execution_seq: ex.execution_seq,
      sim_time_utc: ex.sim_time_utc,
      site_power_kw: ex.site_power_kw,
      capacity_kw: ex.capacity_kw,
      vehicles: ex.vehicles.map((v) => ({ session_id: v.session_id })),
    })
  }

  /** 追加单点；同一仿真时刻只保留 execution_seq 最大的那条（避免曲线“梳齿”） */
  function appendPoint(p: SeriesPoint) {
    const arr = series.value
    const last = arr[arr.length - 1]
    if (!last) {
      arr.push(p)
      return
    }
    if (p.sim_time_utc === last.sim_time_utc) {
      if (p.execution_seq >= last.execution_seq) arr.splice(arr.length - 1, 1, p)
      return
    }
    if (p.sim_time_utc > last.sim_time_utc) arr.push(p)
  }

  async function pollState() {
    try {
      const next = await getState()
      const isNewRun = Boolean(next.run_id) && next.run_id !== seriesRunId.value
      if (isNewRun) {
        // 换运行先清空，避免把上一场的点混进新曲线
        seriesRunId.value = next.run_id
        series.value = []
        metrics.value = null
        events.value = null
      }
      absorbState(next)
      if (isNewRun) void loadSeries(true)
      // 首份 state 到达后补拉指标与事件（页面挂载时 run_id 还不存在）
      if (!metrics.value) void loadMetrics()
      if (!events.value) void loadEvents()
    } catch (e) {
      stateError.value = describeError(e)
      stateErrorAt.value = Date.now()
      // 失败时保留最后一份快照，页面继续可读
    }
  }

  async function pollHealth() {
    try {
      health.value = await getHealth()
    } catch {
      /* health 失败由 state 轮询的错误横幅统一表达，避免双横幅 */
    }
  }

  async function loadSeries(force = false) {
    const runId = state.value?.run_id
    if (!runId) return
    if (seriesLoading.value) return
    if (!force && series.value.length && Date.now() - seriesAt.value < SERIES_TTL_MS) return
    seriesLoading.value = true
    seriesError.value = null
    try {
      const data = await getSeries(runId)
      // 去重 + 排序，防止后端回放顺序抖动
      const byTime = new Map<string, SeriesPoint>()
      for (const p of data) {
        const prev = byTime.get(p.sim_time_utc)
        if (!prev || p.execution_seq >= prev.execution_seq) byTime.set(p.sim_time_utc, p)
      }
      series.value = [...byTime.values()].sort((a, b) =>
        a.sim_time_utc.localeCompare(b.sim_time_utc),
      )
      seriesAt.value = Date.now()
      seriesRunId.value = runId
    } catch (e) {
      seriesError.value = describeError(e)
    } finally {
      seriesLoading.value = false
    }
  }

  async function loadMetrics(force = false) {
    const runId = state.value?.run_id
    if (!runId) return
    if (metrics.value && !force) return
    try {
      metrics.value = await getMetrics(runId)
    } catch {
      /* 指标缺省时页面显示占位，不阻塞 */
    }
  }

  async function loadEvents(force = false) {
    const runId = state.value?.run_id
    if (!runId) return
    if (events.value && !force) return
    try {
      events.value = await getEvents(runId, 100)
    } catch {
      /* 同上 */
    }
  }

  async function refreshAll(force = false) {
    await pollState()
    await Promise.all([loadSeries(force), loadMetrics(force), loadEvents(force)])
  }

  function attach() {
    attached++
    if (attached > 1) return
    void pollHealth()
    void pollState()
    timer = window.setInterval(() => {
      if (!document.hidden) void pollState()
    }, POLL_MS)
    healthTimer = window.setInterval(() => {
      if (!document.hidden) void pollHealth()
    }, HEALTH_MS)
    document.addEventListener('visibilitychange', onVisibility)
  }

  function detach() {
    attached = Math.max(0, attached - 1)
    if (attached > 0) return
    if (timer) window.clearInterval(timer)
    if (healthTimer) window.clearInterval(healthTimer)
    timer = null
    healthTimer = null
    document.removeEventListener('visibilitychange', onVisibility)
  }

  function onVisibility() {
    if (!document.hidden) void pollState()
  }

  return {
    health,
    state,
    metrics,
    events,
    series,
    seriesLoading,
    seriesError,
    seriesAt,
    stateError,
    stateErrorAt,
    lastOkAt,
    busy,
    planSwitching,
    heldPowerAt,
    sitePower,
    capacity,
    activeVehicles,
    chargingCount,
    actualPowerMap,
    isRunning,
    hasRun,
    isMock,
    attach,
    detach,
    pollState,
    pollHealth,
    loadSeries,
    loadMetrics,
    loadEvents,
    refreshAll,
  }
})
