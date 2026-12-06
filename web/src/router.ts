import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'

export interface PageMeta {
  title: string
  eyebrow: string
  step: string
}

const routes: RouteRecordRaw[] = [
  {
    path: '/',
    name: 'overview',
    component: () => import('@/views/OverviewView.vue'),
    meta: { title: '总览大屏', eyebrow: '状态 · 负荷 · 功率', step: '01' },
  },
  {
    path: '/station',
    name: 'station',
    component: () => import('@/views/StationView.vue'),
    meta: { title: '站级拓扑', eyebrow: '20 车位 · 单桩状态', step: '02' },
  },
  {
    path: '/allocation',
    name: 'allocation',
    component: () => import('@/views/AllocationView.vue'),
    meta: { title: '功率分配', eyebrow: '策略输出 · 车辆 × 功率', step: '03' },
  },
  {
    path: '/experiment',
    name: 'experiment',
    component: () => import('@/views/ExperimentView.vue'),
    meta: { title: '实验与对比', eyebrow: '策略 × 容量档 · 28 天', step: '04' },
  },
  {
    path: '/runs',
    name: 'runs',
    component: () => import('@/views/RunsView.vue'),
    meta: { title: '运行记录', eyebrow: '本次运行 · 历史留档', step: '05' },
  },
  {
    path: '/events',
    name: 'events',
    component: () => import('@/views/EventsView.vue'),
    meta: { title: '异常与事件流', eyebrow: '控制指令 · 回执 · 降级', step: '06' },
  },
  {
    path: '/scenario',
    name: 'scenario',
    component: () => import('@/views/ScenarioView.vue'),
    meta: { title: '场景编辑', eyebrow: '自由仿真 · 本机会话', step: '09' },
  },
  {
    path: '/settings',
    name: 'settings',
    component: () => import('@/views/SettingsView.vue'),
    meta: { title: '运行配置', eyebrow: '控制动作 · 均需显式确认', step: '07' },
  },
  {
    path: '/data',
    name: 'data',
    component: () => import('@/views/DataView.vue'),
    meta: { title: '数据与导出', eyebrow: '来源 · 校验 · 运行包', step: '08' },
  },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior: () => ({ top: 0 }),
})

export default router
