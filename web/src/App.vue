<script setup lang="ts">
import { watch } from 'vue'
import { useRoute } from 'vue-router'
import AppShell from '@/components/AppShell.vue'

const route = useRoute()

watch(
  () => route.meta.title,
  (t) => {
    document.title = t ? `${String(t)} · 有序充电调度` : '有序充电调度平台'
  },
  { immediate: true },
)
</script>

<template>
  <AppShell />
</template>
