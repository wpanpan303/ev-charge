/**
 * fetch 封装：统一超时、错误归一化、mock 分流。
 * 前端一律请求 /api/... —— 由 Vite dev proxy 转发到 127.0.0.1:8000，绕开后端 CORS。
 */
import healthMock from '@/mock/health.json'
import stateMock from '@/mock/state.json'
import seriesMock from '@/mock/series.json'
import metricsMock from '@/mock/metrics.json'
import eventsMock from '@/mock/events.json'
import batchMock from '@/mock/batch.json'

export const USE_MOCK =
  import.meta.env.VITE_USE_MOCK === '1' || import.meta.env.MODE === 'mock'

export type ApiErrorKind = 'down' | 'timeout' | 'http' | 'parse'

export class ApiError extends Error {
  kind: ApiErrorKind
  status?: number
  path: string
  at = new Date()

  constructor(kind: ApiErrorKind, path: string, message: string, status?: number) {
    super(message)
    this.name = 'ApiError'
    this.kind = kind
    this.path = path
    this.status = status
  }
}

export function describeError(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.kind === 'down') return '后端未响应 · 请确认 127.0.0.1:8000 正在运行'
    if (e.kind === 'timeout') return '后端响应超时'
    if (e.kind === 'http') return `接口返回 HTTP ${e.status}`
    return '响应解析失败'
  }
  return e instanceof Error ? e.message : '未知错误'
}

const DEFAULT_TIMEOUT = 8000

export async function request<T>(
  path: string,
  init: RequestInit & { timeout?: number } = {},
): Promise<T> {
  if (USE_MOCK) return mockRequest<T>(path, init)
  const ctl = new AbortController()
  const timeout = init.timeout ?? DEFAULT_TIMEOUT
  const timer = window.setTimeout(() => ctl.abort(), timeout)
  try {
    const res = await fetch(`/api${path}`, {
      ...init,
      signal: ctl.signal,
      headers: { 'Content-Type': 'application/json', ...(init.headers ?? {}) },
    })
    if (!res.ok) throw new ApiError('http', path, `HTTP ${res.status}`, res.status)
    return (await res.json()) as T
  } catch (e) {
    if (e instanceof ApiError) throw e
    if (e instanceof DOMException && e.name === 'AbortError')
      throw new ApiError('timeout', path, '请求超时')
    if (e instanceof SyntaxError) throw new ApiError('parse', path, '响应不是合法 JSON')
    throw new ApiError('down', path, '网络请求失败')
  } finally {
    window.clearTimeout(timer)
  }
}

/* ---------------- mock 分流 ---------------- */

const clone = <T>(v: T): T => JSON.parse(JSON.stringify(v))

/** mock 下让仿真时钟缓慢前进，看起来像在跑 */
function nudgeState(base: any) {
  const s = clone(base)
  const now = Date.now()
  const drift = Math.floor((now % 900000) / 9000) * 5 // 每 9 秒 +5 仿真秒
  const baseT = new Date(s.execution.sim_time_utc).getTime()
  s.execution.sim_time_utc = new Date(baseT + drift * 1000).toISOString().replace(/\.\d{3}Z$/, 'Z')
  s.snapshot.sim_time_utc = new Date(baseT + drift * 1000 - 99000)
    .toISOString()
    .replace(/\.\d{3}Z$/, 'Z')
  s.execution.execution_seq = base.execution.execution_seq + Math.floor(drift / 5)
  s.snapshot.snapshot_seq = base.snapshot.snapshot_seq + Math.floor(drift / 300)
  return s
}

async function mockRequest<T>(path: string, init: RequestInit): Promise<T> {
  await new Promise((r) => setTimeout(r, 90))
  const [route] = path.split('?')
  if (init.method === 'POST') {
    // mock 下控制类接口不改变数据，只回执成功；页面上 MOCK 徽标已标明非真实
    return { accepted: true, mock: true } as unknown as T
  }
  switch (true) {
    case route === '/health':
      return { ...clone(healthMock), data_mode: 'mock' } as T
    case route === '/state':
      return nudgeState(stateMock) as T
    case route === '/series':
      return clone(seriesMock) as T
    case route === '/metrics':
      return clone(metricsMock) as T
    case route === '/events':
      return clone(eventsMock) as T
    case route === '/batch/latest':
      return clone(batchMock) as T
    default:
      throw new ApiError('http', path, `mock 未覆盖该接口: ${route}`, 404)
  }
}
