import type { VehicleState } from '@/api/types'

/**
 * 自由仿真核心，逐行对照 D:\ev-charge-c2\ui\free_scenario.py 移植。
 *
 * 与原实现的唯一区别：滚动 LP 必须问后端（POST /api/scenario/plan），
 * 所以 replan / advance 是 async；均分与 EDF 仍然是本地纯函数。
 */

export const STEP_SECONDS = 60
export const STEP_MS = STEP_SECONDS * 1000
export const SCENARIO_BAYS = 20

export type Strategy = 'equal_share' | 'edf' | 'rolling_lp'

export const STRATEGY_LABEL: Record<Strategy, string> = {
  equal_share: '均分',
  edf: '最早离站优先',
  rolling_lp: '滚动 LP',
}

export type SceneStatus = 'arriving' | 'outside' | 'waiting_power' | 'charging' | 'met' | 'left'

export const STATUS_META: Record<
  SceneStatus,
  { label: string; tone: string; color: string; vehicleState: VehicleState }
> = {
  arriving: { label: '等待到达', tone: 'muted', color: '#94A3B8', vehicleState: 'WAITING' },
  outside: { label: '场外排队', tone: 'muted', color: '#94A3B8', vehicleState: 'WAITING' },
  waiting_power: { label: '在位等待供电', tone: 'info', color: '#2563EB', vehicleState: 'QUEUED' },
  charging: { label: '正在充电', tone: 'ok', color: '#16A34A', vehicleState: 'CHARGING' },
  met: { label: '目标已达成', tone: 'muted', color: '#475569', vehicleState: 'TARGET_MET' },
  left: { label: '已离站', tone: 'muted', color: '#CBD5E1', vehicleState: 'TARGET_MET' },
}

export interface ScenarioVehicle {
  name: string
  /** 到达时刻 / 申报离站时刻（epoch ms，仿真时钟） */
  arrival: number
  departure: number
  target: number
  limit: number
  delivered: number
  /** 0-based 车位；null = 未分配 */
  bay: number | null
  connectedAt: number | null
  leftAt: number | null
  power: number
  /** 功率上次变化的仿真时刻 */
  changedAt: number | null
}

export interface PlanVehicle {
  session_id: string
  remaining_kwh: number
  steps_left: number
  max_power_kw: number
  state: string
}

export type Planner = (
  vehicles: PlanVehicle[],
  capacity: number,
  strategy: Strategy,
) => Promise<Record<string, number>>

export const statusOf = (v: ScenarioVehicle, now: number): SceneStatus => {
  if (v.leftAt != null) return 'left'
  if (v.bay == null) return v.arrival > now ? 'arriving' : 'outside'
  if (v.delivered >= v.target - 1e-9) return 'met'
  return v.power > 0 ? 'charging' : 'waiting_power'
}

/** 均分：容量在可受电车辆之间均摊，撞上限的车先满额，剩下的继续摊 */
export function planEqualShare(
  vehicles: ScenarioVehicle[],
  capacity: number,
): Record<string, number> {
  const plan: Record<string, number> = {}
  const pending = vehicles.filter((v) => v.delivered < v.target - 1e-9 && v.limit > 0)
  let remaining = Math.max(0, capacity)
  const tol = 1e-9
  while (pending.length && remaining > tol) {
    const share = remaining / pending.length
    const capped = pending.filter((v) => v.limit <= share + tol)
    if (!capped.length) {
      for (const v of pending) plan[v.name] = share
      remaining = 0
      break
    }
    for (const v of capped) {
      plan[v.name] = v.limit
      remaining -= v.limit
      pending.splice(pending.indexOf(v), 1)
    }
  }
  return plan
}

/** EDF：离站早的先拿；同刻按接入时刻，再按车号，与后端排序键一致 */
export function planEdf(vehicles: ScenarioVehicle[], capacity: number): Record<string, number> {
  const plan: Record<string, number> = {}
  const sorted = vehicles
    .filter((v) => v.delivered < v.target - 1e-9 && v.limit > 0)
    .sort(
      (a, b) =>
        a.departure - b.departure ||
        (a.connectedAt ?? a.arrival) - (b.connectedAt ?? b.arrival) ||
        a.name.localeCompare(b.name),
    )
  let remaining = Math.max(0, capacity)
  for (const v of sorted) {
    if (remaining <= 0) break
    const p = Math.min(v.limit, remaining)
    plan[v.name] = p
    remaining -= p
  }
  return plan
}

export class Scenario {
  now: number
  capacity: number
  strategy: Strategy = 'equal_share'
  vehicles: ScenarioVehicle[] = []
  sequence = 0
  private planner: Planner | null

  constructor(now: number, capacity: number, planner: Planner | null = null) {
    this.now = now
    this.capacity = capacity
    this.planner = planner
  }

  setPlanner(p: Planner | null) {
    this.planner = p
  }

  add(arrivalMinutes: number, stayMinutes: number, target: number, limit: number) {
    const arrival = this.now + arrivalMinutes * 60000
    this.vehicles.push({
      name: `EV${String(this.vehicles.length + 1).padStart(2, '0')}`,
      arrival,
      departure: arrival + stayMinutes * 60000,
      target,
      limit,
      delivered: 0,
      bay: null,
      connectedAt: null,
      leftAt: null,
      power: 0,
      changedAt: null,
    })
  }

  /** 提前离站：只有在站的车才生效 */
  leave(name: string) {
    const v = this.vehicles.find((x) => x.name === name)
    if (!v) return false
    if (v.arrival <= this.now && v.leftAt == null) {
      v.leftAt = this.now
      return true
    }
    return false
  }

  async configure(capacity: number, strategy: Strategy) {
    this.capacity = capacity
    this.strategy = strategy
    await this.replan()
  }

  async replan() {
    for (const v of this.vehicles) {
      v.power = 0
      if (v.leftAt == null && v.departure <= this.now) v.leftAt = v.departure
      if (v.leftAt != null) v.bay = null
    }

    const occupied = new Set(
      this.vehicles.filter((v) => v.bay != null).map((v) => v.bay as number),
    )
    const waiting = this.vehicles
      .filter((v) => v.bay == null && v.leftAt == null && v.arrival <= this.now)
      .sort((a, b) => a.arrival - b.arrival)
    let cursor = 0
    for (const v of waiting) {
      while (cursor < SCENARIO_BAYS && occupied.has(cursor)) cursor++
      if (cursor >= SCENARIO_BAYS) break
      v.bay = cursor
      occupied.add(cursor)
      v.connectedAt ??= this.now
    }

    const connected = this.vehicles.filter((v) => v.bay != null)
    this.sequence += 1
    if (!connected.length || this.capacity <= 0) return

    const plan = await this.solve(connected)
    let allocated = 0
    for (const v of connected) {
      const remaining = Math.max(0, this.capacity - allocated)
      const next =
        v.delivered < v.target - 1e-9
          ? Math.max(0, Math.min(v.limit, remaining, plan[v.name] ?? 0))
          : 0
      if (Math.abs(next - v.power) > 1e-6) v.changedAt = this.now
      v.power = next
      allocated += next
    }
  }

  private async solve(connected: ScenarioVehicle[]): Promise<Record<string, number>> {
    if (this.strategy === 'equal_share') return planEqualShare(connected, this.capacity)
    if (this.strategy === 'edf') return planEdf(connected, this.capacity)
    // 滚动 LP：只走后端，前端不实现线性规划
    if (!this.planner) throw new Error('滚动 LP 需要后端求解，当前接口不可用')
    return this.planner(
      connected.map((v) => ({
        session_id: v.name,
        remaining_kwh: Math.max(0, v.target - v.delivered),
        steps_left: Math.max(0, Math.ceil((v.departure - this.now) / STEP_MS)),
        max_power_kw: v.limit,
        state: 'QUEUED',
      })),
      this.capacity,
      this.strategy,
    )
  }

  /** 推进一个控制周期：按到达 / 离站 / 充满切分边界，逐段积分 */
  async advance() {
    const end = this.now + STEP_MS
    let guard = 0
    while (this.now < end) {
      if (guard++ > 64) break // 病态输入兜底，正常一场最多切开 20 段
      let boundary = end
      for (const v of this.vehicles) {
        if (v.leftAt != null) continue
        if (this.now < v.arrival && v.arrival < boundary) boundary = v.arrival
        if (this.now < v.departure && v.departure < boundary) boundary = v.departure
        if (v.power > 0) {
          const delayMs = ((v.target - v.delivered) / v.power) * 3600_000
          if (delayMs < boundary - this.now) {
            boundary = Math.min(boundary, this.now + Math.max(1, Math.ceil(delayMs)))
          }
        }
      }
      const elapsed = Math.max(0, (boundary - this.now) / 1000)
      for (const v of this.vehicles) {
        if (v.power <= 0) continue
        const delta = (v.power * elapsed) / 3600
        v.delivered = Math.min(v.target, v.delivered + delta)
      }
      this.now = boundary
      await this.replan()
    }
  }

  snapshot() {
    return {
      now: this.now,
      capacity: this.capacity,
      strategy: this.strategy,
      sequence: this.sequence,
      vehicles: this.vehicles.map((v) => ({ ...v })),
    }
  }
}
