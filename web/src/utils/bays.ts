import type { Vehicle, VehicleState } from '@/api/types'
import { assignSlots, effectiveState } from './slots'

export const BAY_COUNT = 20

/**
 * 车位格子的唯一数据结构。
 * 3D 场景、2D 网格、右侧详情都吃这一个类型 —— 切换视图只换渲染层，
 * 映射与选中态不动。任何一处自己算车位号都会导致两个视图对不上。
 */
export interface BayCell {
  /** 1..20，界面显示 P01…P20 */
  bay: number
  label: string
  /** 占用该车位的会话；null = 空闲 */
  id: string | null
  state: VehicleState | null
  power: number
  /** 目标完成度 0..100 */
  pct: number
  /** 3D 标签用的短号 */
  short: string
}

export interface BayOccupant {
  id: string
  state: VehicleState
  power: number
  pct: number
  short: string
}

export function bayLabel(bay: number): string {
  return `P${String(bay).padStart(2, '0')}`
}

/** 把「车位 → 占用者」摊平成 20 个格子；没占用的格子保留，不压缩 */
export function layoutBays(occupants: Map<number, BayOccupant>): BayCell[] {
  return Array.from({ length: BAY_COUNT }, (_, i) => {
    const bay = i + 1
    const o = occupants.get(bay)
    return {
      bay,
      label: bayLabel(bay),
      id: o?.id ?? null,
      state: o?.state ?? null,
      power: o?.power ?? 0,
      pct: Math.max(0, Math.min(100, o?.pct ?? 0)),
      short: o?.short ?? '',
    }
  })
}

/**
 * 回放页的车位映射：后端只给 station_id，没有物理车位，
 * 由 assignSlots 按接入顺序稳定分配。
 */
export function baysFromVehicles(
  vehicles: Vehicle[],
  powerMap: Map<string, number>,
  short: (id: string) => string,
): Map<number, BayOccupant> {
  const slots = assignSlots(vehicles)
  const out = new Map<number, BayOccupant>()
  for (const v of vehicles) {
    const bay = slots.get(v.session_id)
    if (bay == null) continue
    out.set(bay, {
      id: v.session_id,
      state: effectiveState(v, powerMap.get(v.session_id) ?? 0),
      power: powerMap.get(v.session_id) ?? 0,
      pct:
        v.target_energy_kwh > 0
          ? (v.delivered_energy_kwh / v.target_energy_kwh) * 100
          : 0,
      short: short(v.session_id),
    })
  }
  return out
}
