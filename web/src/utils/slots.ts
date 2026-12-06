import type { Vehicle, VehicleState } from '@/api/types'

export const SLOT_COUNT = 20

/**
 * 后端只给 station_id（ACN 站点命名），不提供物理车位号。
 * 这里按「接入顺序」做前端映射：同一会话在整场运行里固定同一车位，
 * 车位号是界面约定，界面上会明确标注这一点，不能当成设备地址使用。
 */
const memory = new Map<string, number>()

export function assignSlots(vehicles: Vehicle[]): Map<string, number> {
  const result = new Map<string, number>()
  // 已在场的会话沿用原车位
  for (const v of vehicles) {
    const kept = memory.get(v.session_id)
    if (kept != null) result.set(v.session_id, kept)
  }
  const used = new Set(result.values())
  const pending = vehicles
    .filter((v) => !result.has(v.session_id))
    .sort((a, b) => a.connection_time_utc.localeCompare(b.connection_time_utc))

  let cursor = 1
  for (const v of pending) {
    while (used.has(cursor) && cursor <= SLOT_COUNT) cursor++
    if (cursor > SLOT_COUNT) break
    result.set(v.session_id, cursor)
    used.add(cursor)
    memory.set(v.session_id, cursor)
  }
  // 离场会话释放车位，供后来车使用
  for (const key of [...memory.keys()]) {
    if (!vehicles.some((v) => v.session_id === key)) memory.delete(key)
  }
  return result
}

export function slotLabel(n: number): string {
  return `P${String(n).padStart(2, '0')}`
}

/**
 * 执行回执里有功率 = 正在充电。
 * 快照是决策时刻的状态，可能还是 QUEUED；界面以“有功率”为准，
 * 否则会出现「6.8 kW 但显示等待充电」这种自相矛盾的格子。
 */
export function effectiveState(v: Vehicle, powerKw: number): VehicleState {
  if (powerKw > 0.001) return 'CHARGING'
  if (v.target_energy_kwh > 0 && v.delivered_energy_kwh >= v.target_energy_kwh - 1e-3)
    return 'TARGET_MET'
  return v.state
}
