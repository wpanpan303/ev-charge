<script setup lang="ts">
withDefaults(
  defineProps<{
    kind?: 'no-run' | 'waiting' | 'filtered' | 'neutral'
    title?: string
    hint?: string
    compact?: boolean
  }>(),
  { kind: 'neutral', title: '', hint: '', compact: false },
)

const defaults = {
  'no-run': {
    title: '尚未开始运行',
    hint: '点击右上「开始运行」后，这里会出现实时负荷与车辆状态。',
  },
  waiting: {
    title: '已连接，等待设备上报第一份执行报告',
    hint: '控制周期 300 仿真秒，首份报告到达前不会有读数。',
  },
  filtered: {
    title: '当前筛选条件下没有记录',
    hint: '清除筛选即可看到全部内容。',
  },
  neutral: { title: '暂无内容', hint: '数据到达后会显示在这里。' },
} as const
</script>

<template>
  <div class="empty" :class="[kind, { compact }]">
    <svg v-if="kind === 'waiting'" class="pulse" viewBox="0 0 32 32" width="30" height="30" aria-hidden="true">
      <circle cx="16" cy="16" r="13" fill="none" stroke="var(--border)" stroke-width="1.5" />
      <circle cx="16" cy="16" r="4" fill="var(--muted)" />
    </svg>
    <svg v-else class="glyph" viewBox="0 0 32 32" width="28" height="28" aria-hidden="true">
      <rect x="5" y="7" width="22" height="18" rx="3" fill="none" stroke="var(--border)" stroke-width="1.5" />
      <path d="M5 13h22" stroke="var(--border)" stroke-width="1.5" />
      <path d="M10 20h6" stroke="var(--muted)" stroke-width="1.5" stroke-linecap="round" />
    </svg>
    <p class="t">{{ title || defaults[kind].title }}</p>
    <p class="h">{{ hint || defaults[kind].hint }}</p>
    <div v-if="$slots.action" class="act"><slot name="action" /></div>
  </div>
</template>

<style scoped>
.empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 3px;
  padding: 44px 24px 46px;
  text-align: center;
}

.empty.compact {
  padding: 24px 16px 26px;
}

.t {
  margin-top: 10px;
  font-size: 13px;
  font-weight: 600;
  color: var(--ink);
}

.h {
  font-size: 12px;
  color: var(--muted);
  max-width: 42ch;
  line-height: 1.65;
}

.act {
  margin-top: 12px;
}

.pulse circle:last-child {
  animation: ping 1.9s ease-in-out infinite;
  transform-origin: 16px 16px;
}

@keyframes ping {
  0%,
  100% {
    opacity: 0.35;
    transform: scale(0.75);
  }
  50% {
    opacity: 1;
    transform: scale(1);
  }
}
</style>
