/**
 * 站级场景几何：等距投影 + 背面剔除 + 明暗着色 + 画家算法。
 *
 * 几何一律来自 public/data/station_scene.json（队友 station_model() 的原样输出），
 * 本文件只负责「把盒子投到屏幕上」，不含任何自造尺寸。
 * 投影公式与 kit/station.js 逐项对齐，保证与 Streamlit 版看到的是同一个场景。
 */

export interface SceneModel {
  /** [x, y, z, 宽, 深, 高, r, g, b] */
  boxes: number[][]
  /** [x, y, side]：车位中心点与朝向 */
  bays: number[][]
  /** [x, y, z, 宽, 深, 高, r, g, b]：车模，坐标相对车位中心 */
  car: number[][]
  width: number
}

export type Rgb = [number, number, number]

export interface Face {
  pts: [number, number][]
  /** 四个角点 depth 的均值，画家算法用 */
  depth: number
  fill: string
}

export interface CameraPose {
  angle: number
  elevation: number
  zoom: number
}

export interface Camera {
  cos: number
  sin: number
  tiltCos: number
  tiltSin: number
  size: number
  project(x: number, y: number, z: number): [number, number, number]
}

/** 默认取景：与任务书 §2.2 一致 */
export const DEFAULT_POSE: CameraPose = { angle: -0.62, elevation: 0.82, zoom: 1 }

export const STATE_RGB: Record<string, Rgb> = {
  CHARGING: [22, 163, 74],
  QUEUED: [37, 99, 235],
  WAITING: [148, 163, 184],
  TARGET_MET: [71, 85, 105],
}

const CORNERS: [number, number, number][] = [
  [-1, -1, -1],
  [1, -1, -1],
  [1, 1, -1],
  [-1, 1, -1],
  [-1, -1, 1],
  [1, -1, 1],
  [1, 1, 1],
  [-1, 1, 1],
]

/** 五个面：四个侧面带外法向 (nx, ny) 与明暗系数，顶面永远可见 */
const FACES: { points: number[]; nx: number; ny: number; light: number }[] = [
  { points: [0, 1, 5, 4], nx: 0, ny: -1, light: 0.7 },
  { points: [1, 2, 6, 5], nx: 1, ny: 0, light: 0.79 },
  { points: [2, 3, 7, 6], nx: 0, ny: 1, light: 0.74 },
  { points: [3, 0, 4, 7], nx: -1, ny: 0, light: 0.83 },
  { points: [4, 5, 6, 7], nx: 0, ny: 0, light: 1 },
]

/** 场地进深（车位方向的长度）：取地面盒子，不另写常量 */
export const modelDepth = (model: SceneModel): number => model.boxes[0]?.[4] ?? 19.2

export const rgbCss = (color: Rgb, light = 1): string =>
  `rgb(${color.map((c) => Math.min(255, Math.max(0, Math.round(c * light)))).join(',')})`

export function hexToRgb(hex: string): Rgb {
  const h = hex.replace('#', '')
  const n = h.length === 3 ? h.split('').map((c) => c + c).join('') : h
  return [
    parseInt(n.slice(0, 2), 16),
    parseInt(n.slice(2, 4), 16),
    parseInt(n.slice(4, 6), 16),
  ]
}

export function createCamera(
  width: number,
  height: number,
  model: SceneModel,
  pose: CameraPose,
): Camera {
  const cos = Math.cos(pose.angle)
  const sin = Math.sin(pose.angle)
  const tiltCos = Math.cos(pose.elevation)
  const tiltSin = Math.sin(pose.elevation)
  const depth = modelDepth(model)
  const projW = Math.abs(cos) * model.width + Math.abs(sin) * depth
  const projH = (Math.abs(sin) * model.width + Math.abs(cos) * depth) * tiltSin + 2 * tiltCos
  const size = Math.min((width - 26) / projW, (height - 38) / projH) * pose.zoom
  return {
    cos,
    sin,
    tiltCos,
    tiltSin,
    size,
    project(x, y, z) {
      const d = x * sin + y * cos
      return [
        width / 2 + (x * cos - y * sin) * size,
        height * 0.52 - (d * tiltSin + z * tiltCos) * size,
        -d * tiltCos + z * tiltSin,
      ]
    },
  }
}

/**
 * 一个盒子 → 最多 3 个可见面。
 * 剔除判据与参考实现一致：侧面法向与视线方向点积 ≥ 0 即背面，不画。
 */
export function boxFaces(box: number[], cam: Camera, tint?: Rgb): Face[] {
  const [x, y, z, w, d, h] = box
  const color: Rgb = tint ?? [box[6], box[7], box[8]]
  const verts = CORNERS.map(([dx, dy, dz]) =>
    cam.project(x + (dx * w) / 2, y + (dy * d) / 2, z + (dz * h) / 2),
  )
  const out: Face[] = []
  for (const f of FACES) {
    const top = f.nx === 0 && f.ny === 0
    if (!top && (f.nx * cam.sin + f.ny * cam.cos) * cam.tiltCos >= -1e-5) continue
    const [a, b, c, e] = f.points
    out.push({
      pts: [
        [verts[a][0], verts[a][1]],
        [verts[b][0], verts[b][1]],
        [verts[c][0], verts[c][1]],
        [verts[e][0], verts[e][1]],
      ],
      depth: (verts[a][2] + verts[b][2] + verts[c][2] + verts[e][2]) / 4,
      fill: rgbCss(color, f.light),
    })
  }
  return out
}

/** 车辆地面投影垫：参考实现的尺寸，比车身略大一圈 */
export const SHADOW = { hx: 1.17, hy: 2.17, z: 0.058 }

export function groundPad(
  cam: Camera,
  x: number,
  y: number,
  fill: string,
  alpha = 1,
): { pts: [number, number][]; depth: number; fill: string; alpha: number } {
  const { hx, hy, z } = SHADOW
  const pts: [number, number][] = [
    [x - hx, y - hy],
    [x + hx, y - hy],
    [x + hx, y + hy],
    [x - hx, y + hy],
  ].map(([px, py]) => {
    const p = cam.project(px, py, z)
    return [p[0], p[1]]
  })
  const dep = cam.project(x, y, z)
  return { pts, depth: dep[2], fill, alpha }
}

/**
 * 车辆摆放：车位中心 + 车模局部坐标 × side 镜像。
 * side = ±1 表示车位在通道两侧，不镜像的话一侧的车会整个翻过来。
 */
export function placeCar(
  carBox: number[],
  bay: number[],
): number[] {
  const [bx, by, side] = bay
  return [bx + carBox[0] * side, by + carBox[1] * side, ...carBox.slice(2)]
}
