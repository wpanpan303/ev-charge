import type { EventsPayload } from '@/api/types'

export type Tone = 'ok' | 'warn' | 'danger' | 'info' | 'muted'

export interface TimelineItem {
  id: string
  at: string
  label: string
  tone: Tone
  detail: string
  ref: string
  raw: Record<string, unknown>
}

export const TYPE_MAP: Record<string, { label: string; tone: Tone }> = {
  started: { label: '开始回放', tone: 'info' },
  finished: { label: '运行结束', tone: 'muted' },
  paused: { label: '暂停', tone: 'warn' },
  resumed: { label: '继续', tone: 'info' },
  capacity_changed: { label: '容量调整', tone: 'warn' },
  fallback: { label: '进入边缘接管', tone: 'warn' },
  resync: { label: '恢复同步', tone: 'info' },
  plan_trimmed: { label: '计划被裁剪', tone: 'warn' },
  plan_rejected: { label: '计划被拒绝', tone: 'danger' },
  ack_timeout: { label: '回执超时', tone: 'danger' },
  limit_exceeded: { label: '功率超限', tone: 'danger' },
}

/**
 * 事件流 = 运行事件 + 未被接受的回执。
 * ACCEPTED 回执每 300 仿真秒一条，全部展示会淹没异常，只保留拒绝/超时。
 */
/** 后端 reason 较长，上屏时换成短标签，完整值仍在详情抽屉里 */
function shortReason(reason: string): string {
  if (/ACCEPTED_CLIPPED/i.test(reason)) return '执行器限幅'
  if (/REJECT/i.test(reason)) return '执行器拒绝'
  if (/TIMEOUT/i.test(reason)) return '未见回执'
  if (/STALE/i.test(reason)) return '回执过期'
  return reason
}

export function buildTimeline(p: EventsPayload | null, limit = 100): TimelineItem[] {
  if (!p) return []
  const out: TimelineItem[] = []

  for (const e of p.events ?? []) {
    const mapped =
      TYPE_MAP[e.event_type] ??
      (e.mode === 'FALLBACK'
        ? TYPE_MAP.fallback
        : e.mode === 'RESYNC'
          ? TYPE_MAP.resync
          : { label: e.event_type, tone: 'muted' as Tone })
    out.push({
      id: `e${e.event_seq}-${e.sim_time_utc}`,
      at: e.sim_time_utc,
      label: mapped.label,
      tone: mapped.tone,
      detail: e.detail || '',
      ref: `#${e.event_seq} · ${e.mode}`,
      raw: e as unknown as Record<string, unknown>,
    })
  }

  for (const a of p.acks ?? []) {
    const clipped = /CLIP/i.test(a.reason)
    // 巡检通过的回执不逐条列出；被裁剪的保留，它是“计划被削”的证据
    if (a.accepted && !clipped) continue
    const timeout = /TIMEOUT|STALE/i.test(a.reason)
    out.push({
      id: `a${a.command_id}`,
      at: a.sim_time_utc,
      label: timeout
        ? TYPE_MAP.ack_timeout.label
        : clipped
          ? TYPE_MAP.plan_trimmed.label
          : TYPE_MAP.plan_rejected.label,
      tone: timeout ? 'danger' : 'warn',
      detail: `${a.command_id.slice(0, 8)} · ${shortReason(a.reason)}`,
      ref: a.command_id.slice(0, 8),
      raw: a as unknown as Record<string, unknown>,
    })
  }

  return out.sort((x, y) => y.at.localeCompare(x.at)).slice(0, limit)
}
