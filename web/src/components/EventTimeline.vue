<script setup lang="ts">
import { computed } from 'vue'
import type { EventsPayload } from '@/api/types'
import { buildTimeline, type TimelineItem } from '@/utils/timeline'
import { fmtSimClock } from '@/utils/format'
import SeverityTag from './SeverityTag.vue'

const props = withDefaults(
  defineProps<{
    payload?: EventsPayload | null
    items?: TimelineItem[]
    loading?: boolean
    limit?: number
  }>(),
  { payload: null, items: undefined, loading: false, limit: 100 },
)

const emit = defineEmits<{ open: [item: TimelineItem] }>()

const rows = computed(() =>
  props.items ? props.items : buildTimeline(props.payload ?? null, props.limit),
)
</script>

<template>
  <div class="tl">
    <div v-if="loading && !rows.length" class="loading">
      <div v-for="i in 4" :key="i" class="skeleton" style="height: 34px; margin-bottom: 8px"></div>
    </div>

    <ol v-else-if="rows.length" class="list">
      <li v-for="it in rows" :key="it.id" class="item">
        <span class="time mono">{{ fmtSimClock(it.at) }}</span>
        <span class="rail" aria-hidden="true"><i :class="it.tone"></i></span>
        <span class="label"><SeverityTag :tone="it.tone" :label="it.label" /></span>
        <span class="detail" :title="it.detail">{{ it.detail || '—' }}</span>
        <span class="ref mono">{{ it.ref }}</span>
        <button class="btn sm ghost" @click="emit('open', it)">详情</button>
      </li>
    </ol>

    <div v-else class="none">
      <p class="none-t">本次运行没有异常事件</p>
      <p class="none-h">
        计划全部被边缘节点接受，未出现裁剪、拒绝、超时或降级。事件流只记录控制面动作，正常运行不会刷屏。
      </p>
    </div>
  </div>
</template>

<style scoped>
.tl {
  min-height: 120px;
}

.list {
  list-style: none;
  margin: 0;
  padding: 2px 0;
}

.item {
  display: grid;
  grid-template-columns: 118px 16px 108px minmax(0, 1fr) 96px auto;
  align-items: center;
  gap: 10px;
  padding: 7px 0;
  border-bottom: 1px solid var(--grid-line);
}

.item:last-child {
  border-bottom: none;
}

.time {
  font-size: 10.5px;
  color: var(--muted);
  letter-spacing: -0.01em;
}

.rail {
  position: relative;
  height: 100%;
  display: flex;
  justify-content: center;
}

.rail::before {
  content: '';
  position: absolute;
  top: -8px;
  bottom: -8px;
  width: 1px;
  background: var(--grid-line);
}

.rail i {
  position: relative;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  margin-top: 5px;
  z-index: 1;
  box-shadow: 0 0 0 3px var(--surface);
}

.rail i.ok {
  background: var(--ok);
}
.rail i.warn {
  background: var(--warn);
}
.rail i.danger {
  background: var(--danger);
}
.rail i.info {
  background: var(--info);
}
.rail i.muted {
  background: var(--muted);
}

.detail {
  font-size: 12px;
  color: var(--ink-2);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ref {
  font-size: 10px;
  color: var(--muted);
  text-align: right;
}

.none {
  padding: 30px 8px 34px;
  text-align: center;
}

.none-t {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--ink);
}

.none-h {
  margin-top: 4px;
  font-size: 11.5px;
  color: var(--muted);
  max-width: 60ch;
  margin-inline: auto;
  line-height: 1.65;
}

@media (max-width: 1360px) {
  .item {
    grid-template-columns: 104px 16px 100px minmax(0, 1fr) auto;
  }
  .ref {
    display: none;
  }
}
</style>
