<script setup lang="ts">
/**
 * 站级 3D 场景（Canvas 2D + 等距投影）。
 * 只用 2D canvas：没有 three.js、没有 WebGL 依赖，首屏不加任何体积。
 * 几何全部来自 station_scene.json，本组件不造尺寸。
 */
import { onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import type { BayCell } from '@/utils/bays'
import { fmtKw } from '@/utils/format'
import {
  DEFAULT_POSE,
  STATE_RGB,
  boxFaces,
  createCamera,
  groundPad,
  placeCar,
  rgbCss,
  type CameraPose,
  type SceneModel,
} from '@/scene/scene'

const props = withDefaults(
  defineProps<{
    cells: BayCell[]
    selected: number | null
    model: SceneModel | null
    height?: number
    onlyCharging?: boolean
  }>(),
  { height: 420, onlyCharging: false },
)

const emit = defineEmits<{ select: [bay: number]; unavailable: [] }>()

interface Hit {
  bay: number
  x: number
  y: number
  rx: number
  ry: number
}

const ANGLE_MIN = -1.35
const ANGLE_MAX = 1.35
const ELEV_MIN = 0.45
const ELEV_MAX = 1.25
const ZOOM_MIN = 0.6
const ZOOM_MAX = 1.6
const MOTION_MS = 420

const wrap = ref<HTMLDivElement | null>(null)
const canvas = ref<HTMLCanvasElement | null>(null)
const pose = reactive<CameraPose>({ ...DEFAULT_POSE })

const reduced =
  typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches

let ctx: CanvasRenderingContext2D | null = null
let frame = 0
let hits: Hit[] = []
let drag: { x: number; y: number; angle: number; elevation: number; moved: boolean } | null = null
let ro: ResizeObserver | null = null
/** 首帧不做入场动画：场景一出现就该是停好的样子 */
let firstDraw = true
/** 车辆进出场动画：id → 时间戳 */
const motion = new Map<string, { enter: number; exit: number | null }>()

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v))
const ease = (t: number) => t * t * (3 - 2 * t)

function schedule() {
  if (!frame) frame = requestAnimationFrame(draw)
}

/** roundRect 在旧内核上没有，自己画一遍，避免整帧报错 */
function pill(
  c: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number,
) {
  const rad = Math.min(r, h / 2, w / 2)
  c.beginPath()
  c.moveTo(x + rad, y)
  c.lineTo(x + w - rad, y)
  c.quadraticCurveTo(x + w, y, x + w, y + rad)
  c.lineTo(x + w, y + h - rad)
  c.quadraticCurveTo(x + w, y + h, x + w - rad, y + h)
  c.lineTo(x + rad, y + h)
  c.quadraticCurveTo(x, y + h, x, y + h - rad)
  c.lineTo(x, y + rad)
  c.quadraticCurveTo(x, y, x + rad, y)
  c.closePath()
}

function face(
  c: CanvasRenderingContext2D,
  pts: [number, number][],
  fill: string,
  alpha = 1,
) {
  c.beginPath()
  pts.forEach(([x, y], i) => (i ? c.lineTo(x, y) : c.moveTo(x, y)))
  c.closePath()
  c.globalAlpha = alpha
  c.fillStyle = fill
  c.fill()
  c.globalAlpha = 1
}

function draw() {
  frame = 0
  const cv = canvas.value
  if (!cv || !ctx) return
  const rect = cv.getBoundingClientRect()
  const w = rect.width
  const h = rect.height
  if (w < 2 || h < 2) return

  const ratio = Math.min(window.devicePixelRatio || 1, 2)
  const dw = Math.round(w * ratio)
  const dh = Math.round(h * ratio)
  if (cv.width !== dw || cv.height !== dh) {
    cv.width = dw
    cv.height = dh
  }
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0)
  ctx.clearRect(0, 0, w, h)
  hits = []

  const model = props.model
  if (!model) return

  const now = performance.now()
  const cam = createCamera(w, h, model, pose)
  const ground: { pts: [number, number][]; depth: number; fill: string; alpha: number }[] = []
  const objects: { pts: [number, number][]; depth: number; fill: string; alpha: number }[] = []
  const labels: {
    bay: number
    label: string
    power: number
    color: [number, number, number]
    alpha: number
    selected: boolean
    center: [number, number, number]
    anchor: [number, number, number]
  }[] = []

  // 1) 场景本体：地面（z < 0.2）先画，其余按深度后画
  for (const box of model.boxes) {
    const faces = boxFaces(box, cam)
    const bucket = box[2] < 0.2 ? ground : objects
    for (const f of faces) bucket.push({ ...f, alpha: 1 })
  }

  // 2) 车辆
  let animating = false
  for (const cell of props.cells) {
    if (!cell.id) continue
    const bay = model.bays[cell.bay - 1]
    if (!bay) continue
    const [bx, by, side] = bay
    const m =
      motion.get(cell.id) ??
      { enter: firstDraw ? now - MOTION_MS : now, exit: null }
    motion.set(cell.id, m)

    if (m.exit != null && (reduced || now - m.exit >= MOTION_MS)) {
      motion.delete(cell.id)
      continue
    }
    const t = reduced
      ? 1
      : clamp((now - (m.exit ?? m.enter)) / MOTION_MS, 0, 1)
    if (t < 1) animating = true
    const eased = ease(t)
    // 从通道中央滑入车位；离场反向滑出
    const y = by * (m.exit == null ? eased : 1 - eased)

    const state = cell.state ?? 'WAITING'
    const color = STATE_RGB[state] ?? STATE_RGB.WAITING
    const gone = m.exit != null
    const isSelected = props.selected === cell.bay && !gone
    const alpha = props.onlyCharging && state !== 'CHARGING' ? 0.28 : 1

    ground.push(
      groundPad(
        cam,
        bx,
        y,
        isSelected ? 'rgba(14,92,87,.42)' : 'rgba(24,48,67,.48)',
        alpha,
      ),
    )

    for (const carBox of model.car) {
      // 车身那一层（原色 #44bcb2 = r68）换成状态色，其余部件保原色
      const tint = carBox[6] === 68 ? color : undefined
      for (const f of boxFaces(placeCar(carBox, [bx, y, side]), cam, tint)) {
        objects.push({ ...f, alpha })
      }
    }

    const center = cam.project(bx, y, 0.65)
    const anchor = cam.project(bx, y, 1.54)
    hits.push({ bay: cell.bay, x: center[0], y: center[1], rx: 14, ry: 16 })
    if (!gone) {
      labels.push({
        bay: cell.bay,
        label: cell.label,
        power: cell.power,
        color,
        alpha,
        selected: isSelected,
        center,
        anchor,
      })
    }
  }

  // 3) 画家算法：地面 → 物体（远到近）
  for (const g of ground) face(ctx, g.pts, g.fill, g.alpha)
  objects.sort((a, b) => a.depth - b.depth)
  for (const o of objects) face(ctx, o.pts, o.fill, o.alpha)

  // 4) 标签 + 命中区
  // 车挤在一起时标签会互相压字：按深度从远到近放，放不下就不放（选中的永远放最后、压最上层）。
  ctx.textAlign = 'center'
  ctx.textBaseline = 'alphabetic'
  ctx.font = '600 11px "JetBrains Mono", Consolas, ui-monospace, monospace'
  const showAll = pose.zoom >= 0.9 && w >= 430
  const boxes: { x1: number; y1: number; x2: number; y2: number }[] = []
  const ordered = [...labels].sort((a, b) => a.center[2] - b.center[2])
  const drawLabel = (l: (typeof labels)[number]) => {
    const [lx, ly] = l.anchor
    const text = l.selected ? `${l.label} · ${fmtKw(l.power)} kW` : l.label
    const width = ctx!.measureText(text).width + 14
    const box = { x1: lx - width / 2, y1: ly - 18, x2: lx + width / 2, y2: ly }
    const clash = boxes.some(
      (b) => box.x1 < b.x2 + 2 && box.x2 > b.x1 - 2 && box.y1 < b.y2 + 1 && box.y2 > b.y1 - 1,
    )
    // 选中的不受避让限制；其余放不下就跳过（点车仍能选中）
    if (clash && !l.selected) return
    boxes.push(box)
    ctx!.globalAlpha = l.alpha
    pill(ctx!, box.x1, box.y1, width, 18, 5)
    ctx!.fillStyle = l.selected ? rgbCss(l.color, 0.92) : 'rgba(16,41,59,.88)'
    ctx!.fill()
    ctx!.fillStyle = l.selected ? '#0d1d28' : '#eef5f9'
    ctx!.fillText(text, lx, ly - 5)
    ctx!.globalAlpha = 1
    hits.push({ bay: l.bay, x: lx, y: ly - 9, rx: width / 2, ry: 9 })
  }
  for (const l of ordered) if (!l.selected && showAll) drawLabel(l)
  for (const l of ordered) if (l.selected) drawLabel(l)

  firstDraw = false
  if (animating) schedule()
}

function markPose() {
  schedule()
}

/* ---------------- 交互 ---------------- */

function onWheel(e: WheelEvent) {
  e.preventDefault()
  pose.zoom = clamp(pose.zoom * (e.deltaY < 0 ? 1.08 : 1 / 1.08), ZOOM_MIN, ZOOM_MAX)
  markPose()
}

function onPointerDown(e: PointerEvent) {
  if (!e.isPrimary || e.button !== 0) return
  ;(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
  drag = { x: e.clientX, y: e.clientY, angle: pose.angle, elevation: pose.elevation, moved: false }
}

function onPointerMove(e: PointerEvent) {
  if (!drag || !e.isPrimary) return
  const dx = e.clientX - drag.x
  const dy = e.clientY - drag.y
  if (!drag.moved && Math.hypot(dx, dy) > 4) drag.moved = true
  if (!drag.moved) return
  pose.angle = clamp(drag.angle + dx * 0.008, ANGLE_MIN, ANGLE_MAX)
  pose.elevation = clamp(drag.elevation + dy * 0.007, ELEV_MIN, ELEV_MAX)
  markPose()
}

function onPointerUp(e: PointerEvent) {
  if (!drag) return
  if (!drag.moved && canvas.value) {
    const box = canvas.value.getBoundingClientRect()
    const x = e.clientX - box.left
    const y = e.clientY - box.top
    const picked = [...hits]
      .reverse()
      .find((h) => Math.abs(x - h.x) <= h.rx && Math.abs(y - h.y) <= h.ry)
    if (picked) emit('select', picked.bay)
  }
  drag = null
}

function resetPose(kind: 'iso' | 'top' | 'all') {
  if (kind === 'all') Object.assign(pose, DEFAULT_POSE)
  else if (kind === 'iso') {
    pose.angle = DEFAULT_POSE.angle
    pose.elevation = DEFAULT_POSE.elevation
  } else {
    // 俯视：只改俯仰，保留当前转角，转到哪儿从哪儿俯下去
    pose.elevation = 1.45
  }
  markPose()
}

function zoomBy(delta: number) {
  pose.zoom = clamp(pose.zoom + delta, ZOOM_MIN, ZOOM_MAX)
  markPose()
}

/* ---------------- 生命周期 ---------------- */

onMounted(() => {
  const cv = canvas.value
  if (!cv) return
  ctx = cv.getContext('2d')
  if (!ctx) {
    // 没有 2D 上下文：交回上层落 2D 网格，不弹错误
    emit('unavailable')
    return
  }
  schedule()
  ro = new ResizeObserver(() => schedule())
  ro.observe(cv)
})

onBeforeUnmount(() => {
  ro?.disconnect()
  if (frame) cancelAnimationFrame(frame)
  frame = 0
  motion.clear()
})

watch(
  () => props.cells.map((c) => `${c.id ?? ''}:${c.state ?? ''}:${c.power}`).join('|'),
  () => {
    const now = performance.now()
    const live = new Set(props.cells.filter((c) => c.id).map((c) => c.id as string))
    for (const [id, m] of motion) {
      if (!live.has(id) && m.exit == null) m.exit = now
    }
    for (const id of live) {
      const prev = motion.get(id)
      motion.set(id, { enter: prev?.enter ?? now, exit: null })
    }
    schedule()
  },
)

watch(
  () => props.selected,
  () => schedule(),
)

watch(
  () => props.model,
  () => {
    motion.clear()
    schedule()
  },
)
</script>

<template>
  <div ref="wrap" class="scene" :style="{ height: `${height}px` }">
    <canvas
      ref="canvas"
      class="cv"
      role="img"
      aria-label="20 车位等距场景，车辆颜色表示状态"
      @wheel="onWheel"
      @pointerdown="onPointerDown"
      @pointermove="onPointerMove"
      @pointerup="onPointerUp"
      @pointercancel="drag = null"
    ></canvas>

    <div class="cam" role="group" aria-label="视角控制">
      <button type="button" @click="resetPose('iso')">斜视</button>
      <button type="button" @click="resetPose('top')">俯视</button>
      <span class="sep" aria-hidden="true"></span>
      <button type="button" aria-label="缩小" @click="zoomBy(-0.1)">−</button>
      <button type="button" aria-label="放大" @click="zoomBy(0.1)">+</button>
      <span class="sep" aria-hidden="true"></span>
      <button type="button" @click="resetPose('all')">复位</button>
    </div>

    <p class="hint">拖动旋转 · 滚轮缩放 · 点车辆看详情</p>
  </div>
</template>

<style scoped>
.scene {
  position: relative;
  max-width: 1040px;
  margin: 0 auto;
  border-radius: var(--radius-sm);
  background:
    radial-gradient(120% 90% at 50% 0%, #fbfcfd 0%, #f2f5f7 62%, #eaeff2 100%);
  border: 1px solid var(--grid-line);
  overflow: hidden;
}

.cv {
  display: block;
  width: 100%;
  height: 100%;
  touch-action: none;
  cursor: grab;
}

.cv:active {
  cursor: grabbing;
}

.cam {
  position: absolute;
  right: 10px;
  top: 10px;
  display: flex;
  align-items: center;
  gap: 2px;
  padding: 3px;
  background: rgba(255, 255, 255, 0.92);
  border: 1px solid var(--border);
  border-radius: 8px;
  box-shadow: var(--shadow-1);
  backdrop-filter: blur(4px);
}

.cam button {
  height: 24px;
  min-width: 26px;
  padding: 0 7px;
  border: none;
  border-radius: 5px;
  background: transparent;
  font-size: 11.5px;
  color: var(--ink-2);
  cursor: pointer;
  line-height: 1;
}

.cam button:hover {
  background: #f1f4f6;
  color: var(--ink);
}

.cam .sep {
  width: 1px;
  height: 13px;
  background: var(--border);
  margin: 0 2px;
}

.hint {
  position: absolute;
  left: 10px;
  bottom: 8px;
  font-size: 10px;
  color: #93a0ad;
  pointer-events: none;
}
</style>
