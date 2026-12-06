/**
 * 与 FastAPI 后端字段一一对应。字段名以后端为准，不做驼峰改造，
 * 避免契约漂移时出现“看着对、取到 undefined”。
 */

export type VehicleState = 'WAITING' | 'QUEUED' | 'CHARGING' | 'TARGET_MET'
export type LinkMode = 'CLOUD' | 'FALLBACK' | 'RESYNC'

export interface DataSource {
  kind?: string
  source_url?: string
  source_sha256?: string
  source_file?: string
  source_record_count?: number
  acquisition?: string
  page_count?: number
  downloaded_at_utc?: string
  pagination_complete?: boolean
  query_window_utc?: { start_utc: string; end_utc: string }
}

export interface Health {
  // 真实接口带三链路布尔；任务书 §4.1 的样本只给了求解器字段，这里都做可选
  broker?: boolean
  edge?: boolean
  database?: boolean
  solver: string | null
  solver_available?: boolean
  strategy: string | null
  strategy_available?: boolean
  strategy_error?: string | null
  data_mode: string
  data_source?: DataSource | null
}

export interface Vehicle {
  session_id: string
  station_id: string
  state: VehicleState
  delivered_energy_kwh: number
  target_energy_kwh: number
  max_power_kw: number
  requested_departure_utc: string
  connection_time_utc: string
}

export interface Snapshot {
  sim_time_utc: string
  capacity_kw: number
  control_period_seconds: number
  snapshot_seq: number
  vehicles: Vehicle[]
}

export interface ExecutionVehicle {
  session_id: string
  actual_power_kw: number
}

export interface Execution {
  sim_time_utc: string
  site_power_kw: number
  capacity_kw: number
  /** null 表示决策点正在切换计划：此时 site_power_kw 会瞬时为 0，前端须沿用上一非空值 */
  command_id: string | null
  plan_version: number
  execution_seq: number
  vehicles: ExecutionVehicle[]
}

export interface StatePayload {
  run_id: string
  data_mode: string
  edge_online: boolean
  stale: boolean
  status: 'running' | 'paused' | 'finished' | 'idle' | string
  mode: LinkMode | string
  snapshot: Snapshot
  execution: Execution
  journal_through_seq: number
}

export interface SeriesPoint {
  execution_seq: number
  sim_time_utc: string
  site_power_kw: number
  capacity_kw: number
  vehicles: { session_id: string; actual_power_kw?: number }[]
}

export interface FormalMetrics {
  eligible_session_count?: number
  excluded_session_count?: number
  total_target_kwh?: number
  total_delivered_kwh?: number
  total_unmet_kwh?: number
  p90_unmet_kwh?: number
  satisfaction_percent?: number
  completion_percent?: number
  peak_power_kw?: number
  limit_exceedance_hours?: number
  solver_time_p50_ms?: number
  solver_time_p95_ms?: number
  solver_failure_count?: number
  fallback_count?: number
  reference_peak_kw?: number | null
  peak_reduction_percent?: number | null
  measurement_scope?: string
  status?: string
}

export interface Metrics {
  data_mode: string
  peak_kw: number
  execution_count: number
  formal_metrics: FormalMetrics | null
  delivered_energy_kwh?: number
  energy_is_exact?: boolean
  closed_session_count?: number
  active_session_count?: number
  unsettled_session_count?: number
  journal_complete?: boolean
  energy_as_of_sim_time_utc?: string
}

export interface RunEvent {
  event_seq: number
  event_type: string
  mode: string
  sim_time_utc: string
  detail: string
  run_id?: string
}

export interface Ack {
  command_id: string
  accepted: boolean
  reason: string
  sim_time_utc: string
  actual_power_kw: Record<string, number>
  snapshot_seq?: number
}

export interface Command {
  command_id: string
  plan_version: number
  sim_time_utc?: string
  valid_from_sim?: string
  expires_at_sim?: string
  snapshot_seq?: number
  power_kw?: Record<string, number>
}

export interface EventsPayload {
  events: RunEvent[]
  acks: Ack[]
  commands: Command[]
}

export interface BatchRun {
  run_id: string
  strategy: string
  capacity_ratio: number | null
  capacity_kw: number
  scenario?: string | null
  metrics: FormalMetrics & { satisfaction_percent: number; total_unmet_kwh?: number }
}

export interface Batch {
  data_mode: string
  batch_id: string
  reference_peak_kw: number
  runs: BatchRun[]
  comparison_figure?: string
}

/* ---- 静态 28 天数据（public/data/b_28d_summary.json） ---- */
export interface Day28 {
  date: string
  equal_share: number
  edf: number
  rolling_lp: number
  unmet?: Record<string, number>
}

export interface Summary28 {
  capacity_kw: number
  window: string
  run_count: number
  days: Day28[]
  means: Record<string, number>
  totals: Record<string, number>
  wins: Record<string, number>
}

/* ---- 自由仿真：POST /api/scenario/plan（任务书 §5.2 契约） ---- */
export interface ScenarioPlanVehicle {
  session_id: string
  remaining_kwh: number
  steps_left: number
  max_power_kw: number
  state: string
}

export interface ScenarioPlanRequest {
  capacity_kw: number
  strategy: string
  step_seconds: number
  vehicles: ScenarioPlanVehicle[]
}

export interface ScenarioPlanResponse {
  /** session_id -> kW；未列出视为 0 */
  plan: Record<string, number>
  used_fallback?: boolean
}
