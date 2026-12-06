import { onBeforeUnmount, onMounted } from 'vue'
import { useLiveStore } from '@/stores/live'

/**
 * 监控类页面（/、/station、/allocation）共用：
 * 挂载时 attach 轮询 + 拉一次曲线，离开时 detach。
 * 曲线不随轮询重拉，30 秒一次或用户手动刷新。
 */
export function useMonitor() {
  const live = useLiveStore()
  let timer: number | null = null

  onMounted(() => {
    live.attach()
    void live.loadSeries()
    void live.loadMetrics()
    void live.loadEvents()
    timer = window.setInterval(() => {
      if (!document.hidden) void live.loadSeries()
    }, 30000)
  })

  onBeforeUnmount(() => {
    if (timer) window.clearInterval(timer)
    live.detach()
  })

  return live
}
