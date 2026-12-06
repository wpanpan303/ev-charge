/** 数字与时间格式化：全站唯一入口，避免各页各写一套精度 */

export const fmtKw = (v: number | null | undefined) =>
  v == null || Number.isNaN(v) ? '—' : v.toFixed(1)

export const fmtKwh = (v: number | null | undefined) =>
  v == null || Number.isNaN(v) ? '—' : v.toFixed(3)

export const fmtPct = (v: number | null | undefined) =>
  v == null || Number.isNaN(v) ? '—' : v.toFixed(1)

/** 进度类百分比向下取整到 0.1：没真正达标不显示 100.0 */
export const fmtPctDown = (v: number) =>
  Number.isFinite(v) ? (Math.floor(v * 10) / 10).toFixed(1) : '—'

/** 差值带符号，两位小数 */
export const fmtDelta = (v: number | null | undefined) =>
  v == null || Number.isNaN(v) ? '—' : `${v >= 0 ? '+' : ''}${v.toFixed(2)}`

export const fmtInt = (v: number | null | undefined) =>
  v == null || Number.isNaN(v) ? '—' : String(Math.round(v))

export function parseUtc(iso: string | null | undefined): Date | null {
  if (!iso) return null
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? null : d
}

const pad = (n: number) => String(n).padStart(2, '0')

/** 仿真时钟：05-02 23:33:42（UTC，不带时区后缀，避免误读为本地时间） */
export function fmtSimClock(iso: string | null | undefined): string {
  const d = parseUtc(iso)
  if (!d) return '—'
  return `${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())} ${pad(d.getUTCHours())}:${pad(
    d.getUTCMinutes(),
  )}:${pad(d.getUTCSeconds())}`
}

/** 墙钟：本地时区 HH:mm:ss */
export function fmtWallClock(ms: number): string {
  const d = new Date(ms)
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
}

/** 相对时间：刚刚 / 12 秒前 */
export function fmtAgo(ms: number | null): string {
  if (!ms) return '—'
  const s = Math.max(0, Math.round((Date.now() - ms) / 1000))
  if (s < 3) return '刚刚'
  if (s < 60) return `${s} 秒前`
  const m = Math.floor(s / 60)
  if (m < 60) return `${m} 分钟前`
  return `${Math.floor(m / 60)} 小时前`
}

/** 会话短号：由 session_id 稳定派生，同一会话全站一致 */
export function sessionShort(id: string): string {
  let h = 0
  for (let i = 0; i < id.length; i++) h = (h * 31 + id.charCodeAt(i)) >>> 0
  return `S${(h % 4096).toString(16).toUpperCase().padStart(3, '0')}`
}

/** 会话接入时刻 HH:mm（UTC） */
export function shortTime(iso: string | null | undefined): string {
  const d = parseUtc(iso)
  return d ? `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}` : '—'
}
