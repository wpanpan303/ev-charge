import type { SceneModel } from './scene'

/**
 * 几何只拉一次：8.6 KB，永久缓存。
 * 走 public/ 静态文件（任务书 §2.1）；后端 /api/station/scene 就绪后把 SOURCE 换掉即可，
 * 上层拿到的仍然是同一个 SceneModel。
 */
const SOURCE = '/data/station_scene.json'

let pending: Promise<SceneModel> | null = null

export function loadScene(): Promise<SceneModel> {
  pending ??= fetch(SOURCE)
    .then((r) => {
      if (!r.ok) throw new Error(`场景几何缺失 HTTP ${r.status}`)
      return r.json() as Promise<SceneModel>
    })
    .catch((e) => {
      // 失败后允许下次重试，不把坏结果永久缓存
      pending = null
      throw e
    })
  return pending
}
