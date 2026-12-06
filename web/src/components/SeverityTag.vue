<script setup lang="ts">
withDefaults(
  defineProps<{
    tone?: 'ok' | 'warn' | 'danger' | 'info' | 'muted'
    label: string
    dot?: boolean
  }>(),
  { tone: 'muted', dot: false },
)
</script>

<template>
  <span class="tag" :class="tone">
    <i v-if="dot" class="d" aria-hidden="true"></i>{{ label }}
  </span>
</template>

<style scoped>
.d {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: currentColor;
  opacity: 0.85;
}
</style>
