<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import EChart from '@/components/EChart.vue'
import EmptyState from '@/components/EmptyState.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import { getBatchLatest, getSummary28d } from '@/api/endpoints'
import { describeError } from '@/api/http'
import type { Batch, Summary28 } from '@/api/types'
import { fmtDelta, fmtInt, fmtKw, fmtPct } from '@/utils/format'

const batch = ref<Batch | null>(null)
const summary = ref<Summary28 | null>(null)
const loading = ref(true)
const error = ref<string | null>(null)

const COLOR = { equal_share: '#6B7A93', edf: '#8B5CF6', rolling_lp: '#0E5C57' }
const NAME = { equal_share: '均分', edf: 'EDF', rolling_lp: '滚动 LP' }
const STRATS = ['equal_share', 'edf', 'rolling_lp'] as const
const RATIOS = [0.6, 0.8, 1.0]

async function load() {
  loading.value = true
  error.value = null
  try {
    const [b, s] = await Promise.all([getBatchLatest(), getSummary28d()])
    batch.value = b
    summary.value = s
  } catch (e) {
    error.value = describeError(e)
  } finally {
    loading.value = false
  }
}

onMounted(load)

/** 同一档位下每个策略的满意度 */
function sat(strategy: string, ratio: number): number | null {
  const r = batch.value?.runs.find(
    (x) => x.strategy === strategy && x.capacity_ratio != null && Math.abs(x.capacity_ratio - ratio) < 1e-6,
  )
  return r ? r.metrics.satisfaction_percent : null
}

function unmet(strategy: string, ratio: number): number | null {
  const r = batch.value?.runs.find(
    (x) => x.strategy === strategy && x.capacity_ratio != null && Math.abs(x.capacity_ratio - ratio) < 1e-6,
  )
  return r?.metrics.total_unmet_kwh ?? null
}

function capAt(ratio: number): number {
  const r = batch.value?.runs.find(
    (x) => x.capacity_ratio != null && Math.abs(x.capacity_ratio - ratio) < 1e-6,
  )
  return r?.capacity_kw ?? 0
}

const asapRun = computed(() => batch.value?.runs.find((r) => r.strategy === 'asap') ?? null)

const barOption = computed(() => {
  const labels = RATIOS.map((r) => `${r.toFixed(1)}×\n${fmtKw(capAt(r))} kW`)
  return {
    animation: false,
    grid: { left: 44, right: 16, top: 34, bottom: 34 },
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      backgroundColor: '#fff',
      borderColor: '#E4E8ED',
      textStyle: { color: '#12181F', fontSize: 12 },
      extraCssText: 'box-shadow:0 8px 24px rgba(16,24,40,.10);border-radius:10px',
      formatter: (ps: any[]) => {
        const idx = ps[0]?.dataIndex ?? 0
        const lines = ps.map(
          (p: any) =>
            `<div style="display:flex;justify-content:space-between;gap:16px"><span>${p.marker}${
              p.seriesName
            }</span><b style="font-family:ui-monospace,monospace">${Number(p.value).toFixed(
              2,
            )}%</b></div>`,
        )
        return `<div style="font-size:11px;color:#8792A0;margin-bottom:4px">${
          RATIOS[idx].toFixed(1)
        }× 容量 · 缺口 ${fmtKw(unmet('rolling_lp', RATIOS[idx]))} kWh(LP)</div>${lines.join('')}`
      },
    },
    legend: {
      top: 0,
      right: 0,
      itemWidth: 9,
      itemHeight: 9,
      itemGap: 14,
      textStyle: { fontSize: 11, color: '#4A5563' },
    },
    xAxis: {
      type: 'category',
      data: labels,
      axisTick: { show: false },
      axisLine: { lineStyle: { color: '#E4E8ED' } },
      axisLabel: {
        color: '#4A5563',
        fontSize: 10.5,
        lineHeight: 14,
        fontFamily: 'ui-monospace,monospace',
      },
    },
    yAxis: {
      type: 'value',
      min: 90,
      max: 96,
      interval: 1,
      name: '满意度 %',
      nameTextStyle: { color: '#A8B1BC', fontSize: 9, align: 'left' },
      splitLine: { lineStyle: { color: '#E9EDF1' } },
      axisLabel: { color: '#94A3B8', fontSize: 10, fontFamily: 'ui-monospace,monospace' },
    },
    series: STRATS.map((s) => ({
      name: NAME[s],
      type: 'bar',
      barWidth: 17,
      barGap: '22%',
      data: RATIOS.map((r) => {
        const v = sat(s, r)
        return v == null ? null : +v.toFixed(2)
      }),
      itemStyle: { color: COLOR[s], borderRadius: [2, 2, 0, 0] },
      // 只在 LP 柱上标数：三根柱同时标会在 1.0× 档叠成一团
      label: {
        show: s === 'rolling_lp',
        position: 'top',
        distance: 5,
        fontSize: 10,
        color: '#0E5C57',
        fontFamily: 'ui-monospace,monospace',
        fontWeight: 600,
        formatter: (p: any) => {
          const base = sat('equal_share', RATIOS[p.dataIndex])
          const d = base == null ? null : p.value - base
          return d == null || Math.abs(d) < 0.005
            ? `${p.value.toFixed(1)}`
            : `${p.value.toFixed(1)}  ${fmtDelta(d)}`
        },
      },
    })),
  }
})

const lineOption = computed(() => {
  const days = summary.value?.days ?? []
  const mk = (key: 'equal_share' | 'edf' | 'rolling_lp', width: number) => ({
    name: NAME[key],
    type: 'line',
    smooth: false,
    showSymbol: false,
    symbolSize: 5,
    data: days.map((d) => d[key]),
    lineStyle: { color: COLOR[key], width },
    itemStyle: { color: COLOR[key] },
  })
  return {
    animation: false,
    grid: { left: 46, right: 16, top: 30, bottom: 26 },
    tooltip: {
      trigger: 'axis',
      backgroundColor: '#fff',
      borderColor: '#E4E8ED',
      textStyle: { color: '#12181F', fontSize: 12 },
      extraCssText: 'box-shadow:0 8px 24px rgba(16,24,40,.10);border-radius:10px',
      formatter: (ps: any[]) => {
        const i = ps[0]?.dataIndex ?? 0
        const d = days[i]
        if (!d) return ''
        const rows = ps
          .map(
            (p: any) =>
              `<div style="display:flex;justify-content:space-between;gap:18px"><span>${p.marker}${
                p.seriesName
              }</span><b style="font-family:ui-monospace,monospace">${Number(p.value).toFixed(
                2,
              )}%</b></div>`,
          )
          .join('')
        return `<div style="font-size:11px;color:#8792A0;margin-bottom:4px">${d.date}</div>${rows}`
      },
    },
    legend: {
      top: 0,
      right: 0,
      itemWidth: 14,
      itemHeight: 2,
      itemGap: 14,
      icon: 'roundRect',
      textStyle: { fontSize: 11, color: '#4A5563' },
    },
    xAxis: {
      type: 'category',
      data: days.map((d) => d.date.slice(5)),
      boundaryGap: false,
      axisTick: { show: false },
      axisLine: { lineStyle: { color: '#E4E8ED' } },
      axisLabel: {
        color: '#94A3B8',
        fontSize: 9.5,
        fontFamily: 'ui-monospace,monospace',
        interval: 2,
        hideOverlap: true,
      },
    },
    yAxis: {
      type: 'value',
      min: 60,
      max: 100,
      interval: 10,
      name: '满意度 %',
      nameTextStyle: { color: '#A8B1BC', fontSize: 9, align: 'left' },
      splitLine: { lineStyle: { color: '#E9EDF1' } },
      axisLabel: { color: '#94A3B8', fontSize: 10, fontFamily: 'ui-monospace,monospace' },
    },
    series: [mk('equal_share', 1.2), mk('edf', 1.2), mk('rolling_lp', 2)],
  }
})

const tightDelta = computed(() => {
  const lp = sat('rolling_lp', 0.6)
  const eq = sat('equal_share', 0.6)
  return lp != null && eq != null ? lp - eq : null
})

const meanDelta = computed(() => {
  const m = summary.value?.means
  if (!m) return null
  return (m.rolling_lp ?? 0) - (m.equal_share ?? 0)
})

const conclusion = computed(() => {
  const parts: string[] = []
  if (tightDelta.value != null)
    parts.push(
      `容量压到 0.6×（${fmtKw(capAt(0.6))} kW）时，滚动 LP 比均分高 ${Math.abs(
        tightDelta.value,
      ).toFixed(2)} pp，缺口少 ${(
        (unmet('equal_share', 0.6) ?? 0) - (unmet('rolling_lp', 0.6) ?? 0)
      ).toFixed(1)} kWh。`,
    )
  if (sat('rolling_lp', 1) != null && sat('equal_share', 1) === sat('rolling_lp', 1))
    parts.push('容量宽裕到 1.0× 时三种策略结果一致 —— 瓶颈不再是算法，而是需求本身。')
  if (meanDelta.value != null)
    parts.push(
      `28 天逐日均值：LP ${fmtPct(summary.value?.means.rolling_lp)}%，均分 ${fmtPct(
        summary.value?.means.equal_share,
      )}%，差 ${fmtDelta(meanDelta.value)} pp。`,
    )
  return parts
})
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <p class="eyebrow">策略 × 容量档 · 28 天</p>
        <h1>实验与对比</h1>
        <p class="lede">
          同一批真实会话、同一执行器，只换策略与站容量。柱图看容量压力，折线看跨日稳定性。
        </p>
      </div>
      <button class="btn" :disabled="loading" @click="load">
        {{ loading ? '加载中…' : '重新加载' }}
      </button>
    </div>

    <ErrorBanner v-if="error" :message="error" :at="null" detail="实验数据为静态批次结果" @retry="load" />

    <div v-if="loading && !batch" class="grid-2">
      <div class="skeleton" style="height: 330px; border-radius: 12px"></div>
      <div class="skeleton" style="height: 330px; border-radius: 12px"></div>
    </div>

    <template v-else-if="batch">
      <div class="grid-2">
        <section class="card">
          <div class="card-hd">
            <h2>满意度 × 容量档</h2>
            <span class="meta">纵轴截断 90–96%</span>
          </div>
          <div class="card-bd tight">
            <EChart :option="barOption" :height="292" />
          </div>
          <p class="note">
            柱顶只在<b>滚动 LP</b> 柱上标数：绝对值 + 相对均分的 Δ（pp）。纵轴从 90 起是为了让 3 个百分点的差距可见，
            所以柱高比例不代表满意度比例，读数请直接读柱顶。
          </p>
        </section>

        <section class="card">
          <div class="card-hd">
            <h2>28 天逐日满意度</h2>
            <span class="meta">{{ summary?.window }} · {{ summary?.run_count }} 次运行</span>
          </div>
          <div class="card-bd tight">
            <EChart :option="lineOption" :height="292" />
          </div>
          <p class="note">
            横轴为 category（日期字符串），不会被 ECharts 解析成年份。三条线颜色固定：均分灰蓝 / EDF 紫 / LP 品牌绿。
          </p>
        </section>
      </div>

      <div class="lower">
        <section class="card">
          <div class="card-hd">
            <h2>汇总</h2>
            <span class="meta">满意度 % · 未达成 kWh</span>
          </div>
          <div class="card-bd tight">
            <div class="matrix">
              <div class="mrow head">
                <span>档位</span>
                <span v-for="r in RATIOS" :key="r" class="mcell">
                  {{ r.toFixed(1) }}× · {{ fmtKw(capAt(r)) }} kW
                </span>
              </div>
              <div v-for="s in STRATS" :key="s" class="mrow">
                <span class="sname">
                  <i class="swatch" :style="{ background: COLOR[s] }" aria-hidden="true"></i>{{ NAME[s] }}
                </span>
                <span v-for="r in RATIOS" :key="r" class="mcell">
                  <b class="num">{{ sat(s, r) == null ? '—' : fmtPct(sat(s, r)) }}</b>
                  <i>缺口 {{ unmet(s, r) == null ? '—' : fmtKw(unmet(s, r)) }}</i>
                </span>
              </div>
            </div>
            <p class="tbl-note">
              1.0× 档三种策略数值完全相同（95.29%），说明该容量下约束不紧；
              ASAP 基线（60 kW，不限策略、能充就充）为 {{ fmtPct(asapRun?.metrics.satisfaction_percent) }}%。
            </p>
          </div>
        </section>

        <section class="card concl">
          <div class="card-hd"><h2>结论</h2></div>
          <ul class="clist">
            <li v-for="(c, i) in conclusion" :key="i">{{ c }}</li>
          </ul>
          <p class="cnote">
            口径：仅统计已离场会话的交付/目标；判定谁“胜”用逐日满意度对比，不使用总量 ——
            不同日的车辆数不同，总量不可直接相加比较。
          </p>
          <p class="cnote mono">
            batch {{ batch.batch_id.slice(0, 24) }} · 参考峰值 {{ fmtKw(batch.reference_peak_kw) }} kW
          </p>
        </section>
      </div>

      <div class="footgrid">
        <section class="card">
          <div class="card-hd">
            <h2>逐日胜出</h2>
            <span class="meta">28 天里满意度最高的策略天数</span>
          </div>
          <div class="wins">
            <div v-for="s in STRATS" :key="s" class="win">
              <span class="swatch" :style="{ background: COLOR[s] }" aria-hidden="true"></span>
              <span class="wn">{{ NAME[s] }}</span>
              <b class="mono">{{ summary?.wins?.[s] ?? 0 }}</b>
              <span class="wd">天</span>
            </div>
          </div>
          <p class="note">
            胜出天数接近（{{ summary?.wins?.equal_share }} / {{ summary?.wins?.edf }} /
            {{ summary?.wins?.rolling_lp }}），说明单日胜负受当日车流影响很大；
            真正稳定的差距要看 28 天均值与缺口总量。
          </p>
        </section>

        <section class="card">
          <div class="card-hd">
            <h2>实验参数</h2>
            <span class="meta">可复现的口径</span>
          </div>
          <dl class="params card-bd tight">
            <div><dt>参考峰值</dt><dd class="mono">{{ fmtKw(batch.reference_peak_kw) }} kW</dd></div>
            <div><dt>容量档</dt><dd class="mono">0.6× / 0.8× / 1.0×</dd></div>
            <div><dt>批次运行数</dt><dd class="mono">{{ batch.runs.length }} 次</dd></div>
            <div><dt>28 天运行数</dt><dd class="mono">{{ summary?.run_count ?? '—' }} 次</dd></div>
            <div><dt>样本会话</dt><dd class="mono">{{ fmtInt(batch.runs[0]?.metrics.eligible_session_count) }} 个计入</dd></div>
            <div><dt>批次 ID</dt><dd class="mono ell" :title="batch.batch_id">{{ batch.batch_id }}</dd></div>
          </dl>
        </section>
      </div>
    </template>

    <EmptyState v-else kind="neutral" title="实验批次不可用" hint="后端 /batch/latest 没有返回可用批次，先完成一次批量实验再回来看。" />
  </div>
</template>

<style scoped>
.note {
  padding: 0 16px 13px;
  font-size: 10.5px;
  color: var(--muted);
  line-height: 1.65;
}

.note b {
  color: var(--ink-2);
}

.lower {
  display: grid;
  grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr);
  gap: var(--space-3);
  align-items: start;
}

.matrix {
  display: flex;
  flex-direction: column;
  border-top: 1px solid var(--border);
}

.mrow {
  display: grid;
  grid-template-columns: 128px repeat(3, minmax(0, 1fr));
  align-items: center;
  gap: 8px;
  padding: 9px 2px;
  border-bottom: 1px solid var(--grid-line);
}

.mrow.head {
  padding-top: 7px;
}

.mrow.head span {
  font-size: 10.5px;
  color: var(--muted);
  letter-spacing: 0.02em;
}

.mrow.head .mcell {
  text-align: right;
  font-family: var(--font-num);
}

.sname {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  color: var(--ink);
  font-weight: 600;
}

.mcell {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  line-height: 1.35;
}

.mcell b {
  font-size: 13px;
  font-weight: 600;
  color: var(--ink);
}

.mcell i {
  font-style: normal;
  font-size: 10px;
  color: var(--muted);
}

.footgrid {
  display: grid;
  grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr);
  gap: var(--space-3);
  align-items: start;
}

.wins {
  display: flex;
  gap: 10px;
  padding: 12px 16px 4px;
}

.win {
  flex: 1;
  display: flex;
  align-items: baseline;
  gap: 6px;
  padding: 9px 12px 10px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: #fbfcfd;
}

.win .wn {
  font-size: 11.5px;
  color: var(--ink-2);
}

.win b {
  margin-left: auto;
  font-size: 20px;
  font-weight: 600;
  letter-spacing: -0.02em;
}

.win .wd {
  font-size: 10px;
  color: var(--muted);
}

.params {
  display: flex;
  flex-direction: column;
  margin: 0;
}

.params > div {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  padding: 6px 0;
  border-bottom: 1px dashed #eff2f5;
}

.params > div:last-child {
  border-bottom: none;
}

.params dt {
  font-size: 11.5px;
  color: var(--muted);
  white-space: nowrap;
}

.params dd {
  margin: 0;
  font-size: 11.5px;
  color: var(--ink);
  text-align: right;
}

.params dd.ell {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 62%;
}

.matrix th {
  font-family: var(--font-ui);
  letter-spacing: 0;
  font-size: 10.5px;
}

.matrix .cell b {
  font-size: 13px;
  font-weight: 600;
  color: var(--ink);
}

.matrix .u {
  display: block;
  font-size: 10px;
  color: var(--muted);
}

.swatch {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 2px;
  margin-right: 6px;
}

.tbl-note {
  font-size: 10.5px;
  color: var(--muted);
  line-height: 1.65;
  padding: 10px 2px 2px;
}

.concl {
  padding-bottom: 4px;
}

.clist {
  margin: 0;
  padding: 10px 16px 4px;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.clist li {
  font-size: 12px;
  color: var(--ink-2);
  line-height: 1.75;
  padding-left: 12px;
  border-left: 2px solid #d5e5e2;
}

.cnote {
  padding: 0 16px 8px;
  font-size: 10.5px;
  color: var(--muted);
  line-height: 1.65;
}

.cnote.mono {
  font-size: 9.5px;
  padding-bottom: 12px;
  color: #b3bcc7;
}

@media (max-width: 1200px) {
  .lower,
  .footgrid {
    grid-template-columns: 1fr;
  }
}
</style>
