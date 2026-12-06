import type { EventsPayload, SeriesPoint, Vehicle } from '@/api/types'
import { buildTimeline } from '@/utils/timeline'

/**
 * 总览「运行画像」的六个数据集。
 * 全部在 computed 里算：series / state / events 没变就不会重算。
 * 数据只来自现有接口，不新增后端字段。
 */
export interface Band {
  key: string
  label: string
  seconds: number
  pct: number
  color: string
}

export interface EventHour {
  label: string
  total: number
  counts: Record<string, number>
}

export interface UnmetRow {
  id: string
  short: string
  kwh: number
  pct: number
}

/**
 * 已结算口径（来自 /metrics）：
 * /state 只返回在场会话，逐台缺口拿不到已离场的那部分，
 * 所以单台榜只能标「仅在场」，总量用这里的已结算数字补上。
 */
export interface SettledScope {
  closed: number
  active: number
  unsettled: number
  totalUnmet: number | null
  p90Unmet: number | null
  eligible: number | null
}

export interface ProfileInput {
  series: SeriesPoint[]
  vehicles: Vehicle[]
  capacity: number
  events: EventsPayload | null
  short: (id: string) => string
  settled?: SettledScope | null
}

const STATE_META = [
  { key: 'CHARGING', label: '充电中', color: '#16A34A' },
  { key: 'QUEUED', label: '等待充电', color: '#2563EB' },
  { key: 'WAITING', label: '等待申报', color: '#94A3B8' },
  { key: 'TARGET_MET', label: '目标已达', color: '#475569' },
] as const

const BAND_META = [
  { key: 'low', label: '≤ 80%', color: '#C7D2DC', test: (r: number) => r <= 0.8 },
  { key: 'mid', label: '80–95%', color: '#8FA9B8', test: (r: number) => r > 0.8 && r < 0.95 },
  {
    key: 'high',
    label: '95–100%',
    color: '#0E5C57',
    test: (r: number) => r >= 0.95 && r <= 1.0001,
  },
  { key: 'over', label: '> 100%', color: '#DC2626', test: (r: number) => r > 1.0001 },
]

const pad2 = (n: number) => String(n).padStart(2, '0')

/** 拆成「日期 + 时刻」两段：跨天时横轴要能看出换了哪一天 */
const simParts = (iso: string) => {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return null
  return {
    day: `${pad2(d.getUTCMonth() + 1)}-${pad2(d.getUTCDate())}`,
    clock: `${pad2(d.getUTCHours())}:${pad2(d.getUTCMinutes())}`,
  }
}

/** 相邻采样的时间差（秒）；首点借用第二点，异常值截断到 0–3600 */
function intervals(points: SeriesPoint[]): number[] {
  const out: number[] = []
  for (let i = 0; i < points.length; i++) {
    const cur = new Date(points[i].sim_time_utc).getTime()
    const prev = i > 0 ? new Date(points[i - 1].sim_time_utc).getTime() : NaN
    let dt = i > 0 ? (cur - prev) / 1000 : NaN
    if (!Number.isFinite(dt)) {
      const next = points[i + 1] ? new Date(points[i + 1].sim_time_utc).getTime() : NaN
      dt = Number.isFinite(next) ? (next - cur) / 1000 : 300
    }
    out.push(Math.max(0, Math.min(3600, dt)))
  }
  if (out.length > 1) {
    const sorted = [...out].sort((a, b) => a - b)
    const step = sorted[Math.floor(sorted.length / 2)]
    if (out[0] <= 0) out[0] = step
  }
  return out
}

export function buildProfile(input: ProfileInput) {
  const points = input.series
  const cap = input.capacity > 0 ? input.capacity : 60
  const dts = intervals(points)

  const parts = points.map((p) => simParts(p.sim_time_utc))
  // labelKeys 是「MM-DD HH:mm」：既保证横轴取值唯一，也方便刻度格式化时判断换天
  const labelKeys = parts.map((x) => (x ? `${x.day} ${x.clock}` : '—'))
  const labels = parts.map((x) => x?.clock ?? '—')
  const crossDay = new Set(parts.map((x) => x?.day).filter(Boolean)).size > 1
  const perStep = points.map((p, i) => +((p.site_power_kw * dts[i]) / 3600).toFixed(4))
  let acc = 0
  const cumulative = perStep.map((v) => {
    acc += v
    return +acc.toFixed(3)
  })
  const spanSeconds = dts.reduce((s, v) => s + v, 0)

  const stateCounts: Record<string, number> = {}
  for (const v of input.vehicles) stateCounts[v.state] = (stateCounts[v.state] ?? 0) + 1
  const states = STATE_META.map((m) => ({ ...m, n: stateCounts[m.key] ?? 0 })).filter(
    (m) => m.n > 0,
  )

  // 逐台榜只能吃 /state 的在场会话；已离场会话的逐台缺口后端没有暴露
  const unmetTop: UnmetRow[] = input.vehicles
    .map((v) => ({
      id: v.session_id,
      short: input.short(v.session_id),
      kwh: Math.max(0, v.target_energy_kwh - v.delivered_energy_kwh),
      pct: v.target_energy_kwh > 0 ? (v.delivered_energy_kwh / v.target_energy_kwh) * 100 : 0,
    }))
    .filter((r) => r.kwh > 0.0005)
    .sort((a, b) => b.kwh - a.kwh)
    .slice(0, 5)

  const s = input.settled ?? null
  const unmetScope = {
    onSite: input.vehicles.length,
    closed: s?.closed ?? 0,
    active: s?.active ?? 0,
    unsettled: s?.unsettled ?? 0,
    eligible: s?.eligible ?? null,
    totalUnmet: s?.totalUnmet ?? null,
    p90Unmet: s?.p90Unmet ?? null,
    hasSettled: (s?.closed ?? 0) > 0,
  }

  const bandSeconds = new Map<string, number>()
  points.forEach((p, i) => {
    const ratio = p.capacity_kw > 0 ? p.site_power_kw / p.capacity_kw : 0
    const meta = BAND_META.find((b) => b.test(ratio)) ?? BAND_META[0]
    bandSeconds.set(meta.key, (bandSeconds.get(meta.key) ?? 0) + dts[i])
  })
  const totalTime = [...bandSeconds.values()].reduce((s, v) => s + v, 0) || 1
  const bands: Band[] = BAND_META.filter(
    (b) => b.key !== 'over' || (bandSeconds.get('over') ?? 0) > 0.5,
  ).map((b) => {
    const seconds = bandSeconds.get(b.key) ?? 0
    return {
      key: b.key,
      label: b.label,
      seconds,
      pct: (seconds / totalTime) * 100,
      color: b.color,
    }
  })

  // 事件按仿真小时聚合；只统计「事件 + 非接受回执」，与事件页同一口径
  const items = buildTimeline(input.events, 100000)
  const typeOrder: string[] = []
  const hourMap = new Map<string, { total: number; counts: Record<string, number> }>()
  for (const it of items) {
    const d = new Date(it.at)
    if (Number.isNaN(d.getTime())) continue
    const hour = `${String(d.getUTCMonth() + 1).padStart(2, '0')}-${String(d.getUTCDate()).padStart(2, '0')} ${String(d.getUTCHours()).padStart(2, '0')}:00`
    const bucket = hourMap.get(hour) ?? { total: 0, counts: {} }
    bucket.total += 1
    bucket.counts[it.label] = (bucket.counts[it.label] ?? 0) + 1
    hourMap.set(hour, bucket)
    if (!typeOrder.includes(it.label)) typeOrder.push(it.label)
  }
  const eventHours: EventHour[] = [...hourMap.entries()]
    .sort((a, b) => a[0].localeCompare(b[0]))
    .map(([label, v]) => ({ label, total: v.total, counts: v.counts }))
  const eventTypes = typeOrder.map((label) => {
    const tone = items.find((i) => i.label === label)?.tone ?? 'muted'
    return { label, tone }
  })

  return {
    samples: points.length,
    spanSeconds,
    totalKwh: acc,
    peakKwh: perStep.length ? Math.max(...perStep) : 0,
    labels,
    labelKeys,
    crossDay,
    cumulative,
    perStep,
    states,
    stateTotal: states.reduce((s, x) => s + x.n, 0),
    unmetTop,
    unmetScope,
    bands,
    bandTotal: totalTime,
    eventHours,
    eventTypes,
    eventTotal: items.length,
    hasSeries: points.length > 1,
    hasVehicles: input.vehicles.length > 0,
    hasEvents: items.length > 0,
  }
}

export type Profile = ReturnType<typeof buildProfile>
