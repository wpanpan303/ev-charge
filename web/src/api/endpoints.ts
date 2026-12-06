import { request } from './http'
import type {
  Batch,
  EventsPayload,
  Health,
  Metrics,
  ScenarioPlanRequest,
  ScenarioPlanResponse,
  SeriesPoint,
  StatePayload,
  Summary28,
} from './types'

export const getHealth = () => request<Health>('/health', { timeout: 4000 })

export const getState = () => request<StatePayload>('/state', { timeout: 4000 })

/** 680 KB 级响应，超时放宽到 15 秒；调用方需自行做骨架/降级 */
export const getSeries = (runId: string) =>
  request<SeriesPoint[]>(`/series?run_id=${encodeURIComponent(runId)}&compact=true`, {
    timeout: 15000,
  })

export const getMetrics = (runId: string) =>
  request<Metrics>(`/metrics?run_id=${encodeURIComponent(runId)}`, { timeout: 8000 })

export const getEvents = (runId: string, limit = 50) =>
  request<EventsPayload>(`/events?run_id=${encodeURIComponent(runId)}&limit=${limit}`, {
    timeout: 8000,
  })

export const getBatchLatest = () => request<Batch>('/batch/latest', { timeout: 8000 })

export const getSummary28d = () =>
  fetch('/data/b_28d_summary.json').then((r) => {
    if (!r.ok) throw new Error(`静态数据缺失 HTTP ${r.status}`)
    return r.json() as Promise<Summary28>
  })

/**
 * 自由仿真的滚动 LP 求解（纯函数：不写库、不落事件、不产生 run）。
 * 接口未就绪时这里会抛错，调用方必须如实标注「暂未开放」，不能降级成均分。
 */
export const scenarioPlan = (body: ScenarioPlanRequest) =>
  request<ScenarioPlanResponse>('/scenario/plan', {
    method: 'POST',
    body: JSON.stringify(body),
    timeout: 8000,
  })

/* ---------------- 控制类：必须由显式按钮触发 ---------------- */

export const uuid = () =>
  (crypto.randomUUID?.() ?? `${Date.now().toString(16)}${Math.random().toString(16).slice(2)}`)
    .replace(/-/g, '')

export const startRun = () =>
  request<{ run_id: string }>('/runs/start', {
    method: 'POST',
    body: JSON.stringify({ request_id: uuid() }),
  })

export const pauseRun = (runId: string, resume = false) =>
  request<unknown>(`/runs/pause${resume ? '?resume=true' : ''}`, {
    method: 'POST',
    body: JSON.stringify({ request_id: uuid(), run_id: runId }),
  })

export const finishRun = (runId: string) =>
  request<unknown>('/runs/finish', {
    method: 'POST',
    body: JSON.stringify({ request_id: uuid(), run_id: runId }),
  })

export const setCapacity = (runId: string, capacityKw: number) =>
  request<unknown>('/site/capacity', {
    method: 'POST',
    body: JSON.stringify({ request_id: uuid(), run_id: runId, capacity_kw: capacityKw }),
  })

export const injectCloudLoss = (runId: string, durationSimSeconds: number) =>
  request<unknown>('/site/cloud-link', {
    method: 'POST',
    body: JSON.stringify({
      request_id: uuid(),
      run_id: runId,
      duration_sim_seconds: durationSimSeconds,
    }),
  })

export const exportUrl = (runId: string) => `/api/runs/${encodeURIComponent(runId)}/export`
