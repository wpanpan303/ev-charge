<script setup lang="ts">
import { computed } from 'vue'
import { fmtAgo } from '@/utils/format'

const props = withDefaults(
  defineProps<{
    message: string
    at?: number | null
    detail?: string
    retryable?: boolean
  }>(),
  { at: null, detail: '', retryable: true },
)

const emit = defineEmits<{ retry: [] }>()

const since = computed(() => (props.at ? fmtAgo(props.at) : ''))
</script>

<template>
  <div class="banner" role="alert">
    <svg viewBox="0 0 16 16" width="15" height="15" aria-hidden="true" class="ic">
      <path
        d="M8 2.4 14.2 13H1.8L8 2.4Z"
        fill="none"
        stroke="currentColor"
        stroke-width="1.4"
        stroke-linejoin="round"
      />
      <path d="M8 6.4v3.1" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" />
      <circle cx="8" cy="11.4" r="0.8" fill="currentColor" />
    </svg>
    <div class="body">
      <p class="msg">{{ message }}</p>
      <p class="meta">
        最后成功更新 {{ since || '—' }}<template v-if="detail"> · {{ detail }}</template>
      </p>
    </div>
    <slot name="action">
      <button v-if="retryable" class="btn sm" @click="emit('retry')">重试</button>
    </slot>
  </div>
</template>

<style scoped>
.banner {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 12px;
  border: 1px solid #f3dfbe;
  background: var(--warn-bg);
  border-radius: var(--radius-sm);
  color: #8a4d05;
}

.ic {
  flex: none;
  color: var(--warn);
}

.body {
  min-width: 0;
  flex: 1;
}

.msg {
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.5;
}

.meta {
  font-family: var(--font-num);
  font-size: 10.5px;
  color: #a8763a;
  letter-spacing: 0.01em;
}
</style>
