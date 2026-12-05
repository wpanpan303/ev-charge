const STATUS = {
  CHARGING: [73, 218, 198], QUEUED: [243, 191, 107],
  WAITING: [158, 183, 207], TARGET_MET: [145, 226, 163],
};
const DT = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit",
  hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});
const number = (value, digits, unit) => value == null ? "—" : `${value.toFixed(digits)}${unit}`;
const rgb = (color, light = 1) => `rgb(${color.map(channel => Math.min(255, Math.round(channel * light))).join(",")})`;
const pose = () => ({ angle: -.39, elevation: .66, zoom: 1 });
const FACES = [
  [[0, 1, 5, 4], 0, -1, .70], [[1, 2, 6, 5], 1, 0, .79],
  [[2, 3, 7, 6], 0, 1, .74], [[3, 0, 4, 7], -1, 0, .83],
  [[4, 5, 6, 7], 0, 0, 1],
];

function boxFaces(box, camera, tint) {
  const [x, y, z, w, d, h, ...color] = box;
  const vertices = [
    [-1, -1, -1], [1, -1, -1], [1, 1, -1], [-1, 1, -1],
    [-1, -1, 1], [1, -1, 1], [1, 1, 1], [-1, 1, 1],
  ].map(([dx, dy, dz]) => camera.project(x + dx*w/2, y + dy*d/2, z + dz*h/2));
  return FACES.filter(([, nx, ny]) => (!nx && !ny) ||
    (nx * camera.sin + ny * camera.cos) * camera.tiltCos < -.00001)
    .map(([points, , , light]) => {
      const face = points.map(index => vertices[index]);
      return { face, depth: face.reduce((sum, point) => sum + point[2], 0) / 4, ink: rgb(tint || color, light) };
    });
}

function polygon(ctx, points, color) {
  ctx.beginPath();
  points.forEach(([x, y], index) => index ? ctx.lineTo(x, y) : ctx.moveTo(x, y));
  ctx.closePath();
  ctx.fillStyle = color;
  ctx.fill();
}

function cameraFor(width, height, model, view) {
  const cos = Math.cos(view.angle), sin = Math.sin(view.angle);
  const tiltCos = Math.cos(view.elevation), tiltSin = Math.sin(view.elevation);
  const projectedWidth = Math.abs(cos) * model.width + Math.abs(sin) * 19.2;
  const projectedHeight = (Math.abs(sin) * model.width + Math.abs(cos) * 19.2) * tiltSin + 2 * tiltCos;
  const size = Math.min((width - 26) / projectedWidth, (height - 38) / projectedHeight) * view.zoom;
  return {
    cos, sin, tiltCos,
    project(x, y, z) {
      const depth = x * sin + y * cos;
      return [width/2 + (x*cos - y*sin)*size, height*.52 - (depth*tiltSin + z*tiltCos)*size,
        -depth*tiltCos + z*tiltSin];
    },
  };
}

function updateMotions(view, data) {
  const now = performance.now();
  if (view.run !== data.run) {
    view.cars.clear();
    view.run = data.run;
    view.selected = null;
  }
  const parked = data.vehicles.filter(row => row.bay != null);
  const active = new Set(parked.map(row => row.vehicle));
  for (const [id, car] of view.cars) {
    if (!active.has(id) && car.exit == null) car.exit = now;
  }
  for (const row of parked) {
    const car = view.cars.get(row.vehicle);
    view.cars.set(row.vehicle, { row, enter: car?.enter ?? now, exit: null });
  }
}

export default function ({ parentElement, data }) {
  const root = parentElement.querySelector(".station");
  const canvas = root.querySelector("canvas");
  const ctx = canvas.getContext("2d");
  const select = root.querySelector(".station-vehicles");
  const detail = root.querySelector(".station-detail");
  const progress = root.querySelector("progress");
  const empty = root.querySelector(".station-empty");
  const toolbar = root.querySelector(".station-camera");
  const view = root.stationView ??= { ...pose(), selected: null, cars: new Map(), hit: [] };
  view.dispose?.();
  const abort = new AbortController();
  const listen = { signal: abort.signal };
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
  let frame = 0;
  if (!ctx || !data) return;
  updateMotions(view, data);

  const feed = root.querySelector(".station-feed");
  const feedText = [data.feed, data.time].filter(Boolean).join(" · ");
  if (feed.textContent !== feedText) feed.textContent = feedText;
  root.querySelector(".station-count").textContent = `${data.vehicles.length} 辆在站 · ${data.bay_count} 个车位`;
  root.querySelector(".station-overlay").textContent = data.overlay;
  for (const button of toolbar.querySelectorAll("button")) button.disabled = !data.model;
  const options = data.vehicles.map(row => [row.vehicle, `${row.vehicle} · ${row.state}`]);
  const optionKey = JSON.stringify(options);
  if (select.dataset.options !== optionKey) {
    select.replaceChildren(...options.map(([id, label]) => new Option(label, id)));
    select.dataset.options = optionKey;
  }
  select.disabled = !options.length;

  function inspector(id) {
    const row = data.vehicles.find(vehicle => vehicle.vehicle === id) || data.vehicles[0];
    view.selected = row?.vehicle ?? null;
    if (row) select.value = row.vehicle;
    detail.hidden = !row;
    empty.hidden = !!row;
    if (!row) {
      empty.textContent = data.empty;
      return;
    }
    detail.style.setProperty("--vehicle-status", rgb(STATUS[row.status]));
    const values = {
      name: row.vehicle, state: row.state,
      power: number(row.actual_power_kw, 2, " kW"),
      delivered: number(row.delivered_energy_kwh, 3, " kWh"),
      target: number(row.target_energy_kwh, 2, " kWh"),
      percent: number(row.target_completion_percent, 1, "%"),
      bay: row.bay == null ? "未分配示意车位" : `P${String(row.bay + 1).padStart(2, "0")}`,
      departure: row.departure ? DT.format(new Date(row.departure)) : "—",
    };
    for (const [field, value] of Object.entries(values)) detail.querySelector(`[data-field="${field}"]`).textContent = value;
    progress.hidden = row.target_completion_percent == null;
    progress.max = 100;
    progress.value = row.target_completion_percent ?? 0;
  }

  function queueDraw() {
    if (!frame) frame = requestAnimationFrame(draw);
  }

  function draw(now) {
    frame = 0;
    const { width, height } = canvas.getBoundingClientRect();
    if (width < 2 || height < 2) return;
    const ratio = Math.min(devicePixelRatio || 1, 2);
    const dw = Math.round(width * ratio), dh = Math.round(height * ratio);
    if (canvas.width !== dw || canvas.height !== dh) {
      canvas.width = dw;
      canvas.height = dh;
    }
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, width, height);
    view.hit = [];
    if (!data.model) return;
    const camera = cameraFor(width, height, data.model, view);
    const { project } = camera;
    const ground = [], objects = [], labels = [];
    for (const box of data.model.boxes) (box[2] < .2 ? ground : objects).push(...boxFaces(box, camera));
    const elapsed = 520;
    let moving = false;
    for (const [id, car] of view.cars) {
      const [x, bayY, side] = data.model.bays[car.row.bay] || [];
      if (x == null || (car.exit != null && (reduced || now - car.exit >= elapsed))) {
        view.cars.delete(id);
        continue;
      }
      const fraction = reduced ? 1 : Math.max(0, Math.min(1, (now - (car.exit ?? car.enter)) / elapsed));
      moving ||= fraction < 1;
      const eased = fraction * fraction * (3 - 2 * fraction);
      const y = bayY * (car.exit == null ? eased : 1 - eased);
      const color = STATUS[car.row.status];
      const selected = id === view.selected && car.exit == null;
      ground.push({
        face: [project(x-1.17, y-2.17, .058), project(x+1.17, y-2.17, .058),
          project(x+1.17, y+2.17, .058), project(x-1.17, y+2.17, .058)],
        ink: selected ? "#2d9fa87d" : "#1830437a",
      });
      for (const box of data.model.car) {
        const placed = [x + box[0]*side, y + box[1]*side, ...box.slice(2)];
        objects.push(...boxFaces(placed, camera, box[6] === 68 ? color : null));
      }
      const cx = x, cy = side * 7.59;
      if (fraction === 1 && car.exit == null) {
        const [sx, sy, depth] = project(cx, cy, 1.02);
        objects.push({ face: [[sx-2, sy-2], [sx+2, sy-2], [sx+2, sy+2], [sx-2, sy+2]], ink: rgb(color), depth });
      }
      if (car.exit == null) labels.push({ id, selected, color, center: project(x, y, .65), anchor: project(x, y, 1.54) });
    }
    for (const item of ground) polygon(ctx, item.face, item.ink);
    for (const item of objects.sort((a, b) => a.depth - b.depth)) polygon(ctx, item.face, item.ink);
    labels.sort((a, b) => Number(a.selected) - Number(b.selected) || a.center[2] - b.center[2]);
    for (const { id, selected, color, center, anchor } of labels) {
      const [x, y] = anchor;
      const showLabel = selected || (labels.length <= 18 && view.zoom >= .85 && width >= 430);
      view.hit.push({ id, x: center[0], y: center[1], rx: 14, ry: 16 });
      if (!showLabel) continue;
      const label = selected ? id : id.slice(7);
      ctx.font = "600 12px system-ui";
      const length = ctx.measureText(label).width + 14;
      ctx.beginPath();
      ctx.roundRect(x - length/2, y - 20, length, 20, 5);
      ctx.fillStyle = selected ? rgb(color) : "#10293be8";
      ctx.fill();
      ctx.fillStyle = selected ? "#10293b" : "#edf7fc";
      ctx.textAlign = "center";
      ctx.fillText(label, x, y - 6);
      view.hit.push({ id, x, y: y - 10, rx: length/2, ry: 10 });
    }
    if (moving) queueDraw();
  }

  function markCamera(current) {
    for (const button of toolbar.querySelectorAll("[aria-pressed]")) {
      button.setAttribute("aria-pressed", String(button.dataset.view === current));
    }
  }
  function zoomBy(factor) {
    view.zoom = Math.max(.65, Math.min(3.5, view.zoom * factor));
    queueDraw();
  }
  toolbar.addEventListener("click", event => {
    const action = event.target.closest("button")?.dataset.view;
    if (action === "in" || action === "out") zoomBy(action === "in" ? 1.24 : 1/1.24);
    if (action === "reset" || action === "angle" || action === "top") {
      const zoom = view.zoom;
      Object.assign(view, pose());
      if (action !== "reset") view.zoom = zoom;
      if (action === "top") Object.assign(view, { angle: 0, elevation: Math.PI/2 });
      markCamera(action === "top" ? "top" : "angle");
      queueDraw();
    }
  }, listen);
  select.addEventListener("change", () => { inspector(select.value); queueDraw(); }, listen);
  canvas.addEventListener("pointerdown", event => {
    if (!data.model || !event.isPrimary || event.button !== 0) return;
    canvas.setPointerCapture(event.pointerId);
    view.drag = { x: event.clientX, y: event.clientY, angle: view.angle, elevation: view.elevation, moved: false };
  }, listen);
  canvas.addEventListener("pointermove", event => {
    const drag = view.drag;
    if (!drag || !event.isPrimary) return;
    const dx = event.clientX - drag.x, dy = event.clientY - drag.y;
    drag.moved ||= Math.hypot(dx, dy) > 4;
    if (!drag.moved) return;
    view.angle = drag.angle + dx * .008;
    view.elevation = Math.max(.24, Math.min(Math.PI/2, drag.elevation + dy * .007));
    canvas.classList.add("rotating");
    markCamera(null);
    queueDraw();
  }, listen);
  canvas.addEventListener("pointerup", event => {
    const drag = view.drag;
    if (!drag || !event.isPrimary) return;
    if (!drag.moved) {
      const bounds = canvas.getBoundingClientRect();
      const x = event.clientX - bounds.left, y = event.clientY - bounds.top;
      const picked = [...view.hit].reverse().find(hit => Math.abs(x-hit.x) <= hit.rx && Math.abs(y-hit.y) <= hit.ry);
      if (picked) { inspector(picked.id); queueDraw(); }
    }
    view.drag = null;
    canvas.classList.remove("rotating");
  }, listen);
  canvas.addEventListener("lostpointercapture", () => {
    view.drag = null;
    canvas.classList.remove("rotating");
  }, listen);
  inspector(view.selected);
  const observer = new ResizeObserver(queueDraw);
  observer.observe(canvas);
  queueDraw();
  const dispose = () => {
    observer.disconnect();
    abort.abort();
    cancelAnimationFrame(frame);
    if (view.dispose === dispose) view.dispose = null;
  };
  view.dispose = dispose;
  return dispose;
}
