<script setup lang="ts">
import { computed, onMounted } from 'vue'
import PowerChart from '@/components/PowerChart.vue'
import EmptyState from '@/components/EmptyState.vue'
import { useLiveStore } from '@/stores/live'
import { exportUrl } from '@/api/endpoints'
import { fmtInt, fmtKwh, fmtKw, fmtPct, fmtSimClock } from '@/utils/format'

const live = useLiveStore()

onMounted(async () => {
  await live.pollState()
  void live.loadMetrics()
  void live.loadSeries()
})

const fm = computed(() => live.metrics?.formal_metrics ?? null)
const runId = computed(() => live.state?.run_id ?? '')

const facts = computed(() => [
  { k: '运行 ID', v: runId.value || '—', mono: true },
  { k: '数据模式', v: live.state?.data_mode ?? '—' },
  { k: '链路模式', v: live.state?.mode ?? '—' },
  { k: '已结算会话', v: `${fmtInt(live.metrics?.closed_session_count)} 个` },
  { k: '计入指标会话', v: `${fmtInt(fm.value?.eligible_session_count)} 个` },
  { k: '剔除会话', v: `${fmtInt(fm.value?.excluded_session_count)} 个` },
  { k: '能量是否精确', v: live.metrics?.energy_is_exact ? '是（台账闭合）' : '否' },
  { k: '统计口径', v: fm.value?.measurement_scope === 'departed_sessions_only' ? '仅已离场会话' : '—' },
  { k: '能量截止时刻', v: fmtSimClock(live.metrics?.energy_as_of_sim_time_utc) },
])

const hasSettled = computed(() => (live.metrics?.closed_session_count ?? 0) > 0)

const tiles = computed(() => [
  {
    k: '满意度',
    v: hasSettled.value ? fmtPct(fm.value?.satisfaction_percent) : '—',
    u: hasSettled.value ? '%' : '',
    note: hasSettled.value ? '交付 / 目标' : '尚无会话离场',
  },
  {
    k: '完成率',
    v: hasSettled.value ? fmtPct(fm.value?.completion_percent) : '—',
    u: hasSettled.value ? '%' : '',
    note: '全额达成会话占比',
  },
  { k: '已交付电量', v: fmtKwh(fm.value?.total_delivered_kwh), u: 'kWh', note: '台账累计' },
  { k: '目标电量', v: fmtKwh(fm.value?.total_target_kwh), u: 'kWh', note: '申报需求合计' },
  { k: '未达成电量', v: fmtKwh(fm.value?.total_unmet_kwh), u: 'kWh', note: '缺口合计' },
  { k: 'p90 缺口', v: fmtKwh(fm.value?.p90_unmet_kwh), u: 'kWh', note: '90% 车辆不超过' },
  { k: '求解耗时 p95', v: fm.value?.solver_time_p95_ms?.toFixed(1) ?? '—', u: 'ms', note: '策略调用墙钟' },
  { k: '超限时长', v: (fm.value?.limit_exceedance_hours ?? 0).toFixed(2), u: 'h', note: '超过站点容量' },
])
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <p class="eyebrow">本次运行 · 历史留档</p>
        <h1>运行记录</h1>
        <p class="lede">一次回放的结算指标与功率轨迹。指标只统计已离场会话，未离场的不计入分母。</p>
      </div>
      <a
        v-if="runId"
        class="btn primary"
        :href="exportUrl(runId)"
        download
      >
        导出运行包（ZIP）
      </a>
    </div>

    <EmptyState v-if="!live.hasRun" kind="no-run" hint="开始运行后，本次运行的结算指标会出现在这里。" />

    <template v-else>
      <div class="tiles">
        <div v-for="t in tiles" :key="t.k" class="tile card">
          <p class="field-label">{{ t.k }}</p>
          <p class="v"><b class="mono">{{ t.v }}</b><i>{{ t.u }}</i></p>
          <p class="n">{{ t.note }}</p>
        </div>
      </div>

      <div class="mid">
        <section class="card">
          <div class="card-hd">
            <h2>功率轨迹</h2>
            <span class="meta">原始 {{ live.series.length }} 点 · 显示已降采样</span>
          </div>
          <div class="card-bd tight">
            <PowerChart :points="live.series" :capacity="live.capacity" :height="200" />
          </div>
        </section>

        <section class="card">
          <div class="card-hd"><h2>运行口径</h2></div>
          <dl class="facts card-bd tight">
            <div v-for="f in facts" :key="f.k" class="f">
              <dt>{{ f.k }}</dt>
              <dd :class="{ mono: f.mono }">{{ f.v }}</dd>
            </div>
          </dl>
        </section>
      </div>

      <section class="card">
        <div class="card-hd">
          <h2>历史运行</h2>
          <span class="meta">本期不做留档检索</span>
        </div>
        <EmptyState
          kind="neutral"
          compact
          title="历史列表尚未接入"
          hint="后端当前只暴露 latest 批次与单次运行详情，没有运行列表接口。本期如实留白，不伪造历史记录。"
        />
      </section>
    </template>
  </div>
</template>

<style scoped>
.tiles {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--space-3);
}

.tile {
  padding: 12px 15px 13px;
}

.v {
  display: flex;
  align-items: baseline;
  gap: 5px;
  margin-top: 3px;
}

.v b {
  font-size: 22px;
  font-weight: 600;
  letter-spacing: -0.02em;
  line-height: 1.2;
}

.v i {
  font-style: normal;
  font-size: 10.5px;
  color: var(--muted);
}

.n {
  font-size: 10.5px;
  color: var(--muted);
  margin-top: 2px;
}

.mid {
  display: grid;
  grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr);
  gap: var(--space-3);
  align-items: start;
}

.facts {
  display: flex;
  flex-direction: column;
  margin: 0;
}

.f {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  padding: 6px 0;
  border-bottom: 1px dashed #eff2f5;
}

.f:last-child {
  border-bottom: none;
}

dt {
  font-size: 11.5px;
  color: var(--muted);
}

dd {
  margin: 0;
  font-size: 11.5px;
  color: var(--ink);
  text-align: right;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 62%;
  white-space: nowrap;
}

@media (max-width: 1440px) {
  .tiles {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
  .v b {
    font-size: 19px;
  }
}
</style>
