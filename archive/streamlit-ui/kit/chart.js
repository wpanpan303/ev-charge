// 图表公共库：拼接在每个图表组件脚本之前。只画 SVG，不依赖第三方库。
const KIT = (() => {
  const NS = "http://www.w3.org/2000/svg";
  const pad = (value) => String(value).padStart(2, "0");
  const node = (name, attrs = {}, parent) => {
    const item = document.createElementNS(NS, name);
    for (const [key, value] of Object.entries(attrs)) item.setAttribute(key, value);
    if (parent) parent.appendChild(item);
    return item;
  };
  const clock = (seconds, withSeconds = false) => {
    if (seconds == null || Number.isNaN(seconds)) return "—";
    const date = new Date(seconds * 1000);
    const text = `${pad(date.getUTCMonth() + 1)}-${pad(date.getUTCDate())} ${pad(date.getUTCHours())}:${pad(date.getUTCMinutes())}`;
    return withSeconds ? `${text}:${pad(date.getUTCSeconds())}` : text;
  };
  const fixed = (value, digits) => value == null || Number.isNaN(value) ? "—" : value.toFixed(digits);
  const MONO = '"IBM Plex Mono","JetBrains Mono","Cascadia Code","SF Mono",Consolas,monospace';
  return { NS, pad, node, clock, fixed, MONO };
})();

function kitStep(points, x, y) {
  // 阶梯线：数值变化处先竖直再水平，和“一个决策区间内功率不变”的事实一致。
  let path = "";
  points.forEach(([time, value], index) => {
    const px = x(time), py = y(value);
    if (index === 0) { path += `M${px},${py}`; return; }
    const previous = y(points[index - 1][1]);
    path += previous === py ? `L${px},${py}` : `L${px},${previous}L${px},${py}`;
  });
  return path;
}

function kitChart(container, onHover = () => {}) {
  const plot = container.querySelector(".kc-plot");
  const svg = plot.querySelector("svg");
  const tip = plot.querySelector(".kc-tip");
  const skeleton = container.querySelector(".kc-skel");
  const empty = container.querySelector(".kc-empty");
  const layers = {};
  for (const name of ["bands", "focus", "grid", "area", "capacity", "count", "power", "marks", "hover", "labels"])
    layers[name] = KIT.node("g", { class: `kc-${name}` }, svg);
  const state = { data: null, xs: [], hover: -1 };
  const padL = 46, padR = 46, padT = 16, padB = 28;

  function line(points, layer, attrs) {
    if (points.length < 2) return null;
    return KIT.node("path", { ...attrs, d: points.map(([t, v], i) => `${i ? "L" : "M"}${t},${v}`).join("") }, layer);
  }

  function draw() {
    for (const layer of Object.values(layers)) layer.replaceChildren();
    const width = plot.clientWidth, height = plot.clientHeight;
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.setAttribute("width", width);
    svg.setAttribute("height", height);
    const data = state.data;
    const has = data && data.t.length > 0;
    svg.hidden = !has;
    skeleton.hidden = has || !data || data.skeleton === false;
    empty.hidden = has || !data || !data.empty;
    if (!has) { state.xs = []; return; }
    empty.textContent = data.empty || "";

    const t0 = data.t[0], span = Math.max(60, data.t[data.t.length - 1] - t0);
    const x = (time) => padL + (time - t0) / span * (width - padL - padR);
    const top = Math.max(10, ...data.c, ...data.p) * 1.14;
    const y = (value) => padT + (1 - value / top) * (height - padT - padB);
    const counts = data.n.filter((value) => value != null);
    const countTop = Math.max(1, ...counts);
    const y2 = (value) => padT + (1 - value / countTop) * (height - padT - padB);
    state.xs = data.t.map(x);
    state.x = x; state.y = y;

    for (const band of data.bands || []) {
      const left = x(band.t0), right = x(band.t1);
      KIT.node("rect", { x: left, y: padT, width: Math.max(2, right - left), height: height - padT - padB,
        fill: band.mode === "RESYNC" ? "#7FB3E6" : "#F3A94B", "fill-opacity": .17 }, layers.bands);
      if (right - left > 78) KIT.node("text", { x: left + 6, y: padT + 12, class: "kc-band" }, layers.bands).textContent = band.mode;
    }
    if (data.focus) {
      const left = x(data.focus[0]), right = x(data.focus[1]);
      KIT.node("rect", { x: left, y: padT, width: Math.max(3, right - left), height: height - padT - padB,
        fill: "#49DAC6", "fill-opacity": .2, stroke: "#49DAC6", "stroke-opacity": .7, "stroke-dasharray": "3 3" }, layers.focus);
    }

    for (const fraction of [0, .25, .5, .75, 1]) {
      const value = top * fraction, py = y(value);
      KIT.node("line", { x1: padL, x2: width - padR, y1: py, y2: py, class: "kc-grid" }, layers.grid);
      KIT.node("text", { x: padL - 8, y: py + 4, class: "kc-axis", "text-anchor": "end" }, layers.labels).textContent = Math.round(value);
    }
    KIT.node("text", { x: padL - 8, y: padT - 4, class: "kc-unit", "text-anchor": "end" }, layers.labels).textContent = "kW";
    for (const fraction of [0, .5, 1]) {
      const value = countTop * fraction;
      // 右轴顶部刻度带上单位，完整名称在图例里，避免轴标题和刻度挤在一起。
      const unit = fraction === 1 ? ` ${data.countShort || "辆"}` : "";
      KIT.node("text", { x: width - padR + 8, y: y2(value) + 4, class: "kc-axis", "text-anchor": "start" }, layers.labels).textContent = (Number.isInteger(value) ? value : value.toFixed(1)) + unit;
    }
    [0, .25, .5, .75, 1].forEach((fraction, index, all) => {
      const time = t0 + span * fraction, px = x(time);
      KIT.node("line", { x1: px, x2: px, y1: height - padB, y2: height - padB + 4, class: "kc-grid" }, layers.grid);
      KIT.node("text", { x: px, y: height - padB + 17, class: "kc-axis", "text-anchor": index === 0 ? "start" : index === all.length - 1 ? "end" : "middle" }, layers.labels)
        .textContent = KIT.clock(time);
    });

    const capacity = data.t.map((time, index) => [time, data.c[index]]);
    line(capacity, layers.capacity, { class: "kc-capacity" });
    const count = data.t.map((time, index) => [time, data.n[index]]).filter(([, value]) => value != null);
    if (count.length > 1) KIT.node("path", { class: "kc-count", d: kitStep(count, x, y2) }, layers.count);
    const power = data.t.map((time, index) => [time, y(data.p[index])]);
    KIT.node("path", { class: "kc-area", d: `${power.map(([px, py], i) => `${i ? "L" : "M"}${px},${py}`).join("")}L${x(data.t[data.t.length - 1])},${y(0)}L${padL},${y(0)}Z` }, layers.area);
    line(power, layers.power, { class: "kc-power" });
    if (capacity.length) {
      const last = capacity[capacity.length - 1];
      KIT.node("text", { x: x(last[0]) + 2, y: y(last[1]) - 7, class: "kc-capacity-label", "text-anchor": "end" }, layers.labels)
        .textContent = `容量 ${last[1].toFixed(1)} kW`;
    }
    for (const mark of data.marks || []) {
      const px = x(mark.t);
      KIT.node("line", { x1: px, x2: px, y1: padT, y2: height - padB, class: "kc-mark" }, layers.marks);
      KIT.node("text", { x: px + 5, y: padT + 26, class: "kc-mark-label" }, layers.marks).textContent = mark.label;
    }
    if (state.hover >= 0) hover(state.hover, null);
  }

  function hover(index, event) {
    const data = state.data;
    const changed = index !== state.hover;
    state.hover = index;
    layers.hover.replaceChildren();
    tip.hidden = index < 0;
    if (index < 0 || !data) { if (changed) onHover(null); return; }
    const point = { t: data.t[index], p: data.p[index], c: data.c[index], n: data.n[index] };
    const px = state.xs[index], py = state.y(point.p);
    KIT.node("line", { x1: px, x2: px, y1: padT, y2: svg.clientHeight - padB, class: "kc-cross" }, layers.hover);
    KIT.node("circle", { cx: px, cy: py, r: 4.5, class: "kc-dot" }, layers.hover);
    tip.replaceChildren();
    const row = (label, value, tone = "") => {
      const item = document.createElement("div");
      item.className = `kc-tip-row ${tone}`;
      const name = document.createElement("span"), amount = document.createElement("b");
      name.textContent = label; amount.textContent = value;
      item.append(name, amount); tip.appendChild(item);
    };
    row(KIT.clock(point.t, true), "（仿真）", "is-time");
    row("总功率", `${KIT.fixed(point.p, 1)} kW`, "is-power");
    row("容量", `${KIT.fixed(point.c, 1)} kW`);
    if (point.n != null) row(data.countUnit || "在充车辆", `${point.n} 辆`);
    const width = plot.clientWidth;
    tip.style.left = px > width * .62 ? "" : `${px + 14}px`;
    tip.style.right = px > width * .62 ? `${width - px + 14}px` : "";
    if (changed || event) onHover(point);
  }

  const move = (event) => {
    const data = state.data;
    if (!data || !data.t.length) return;
    const px = event.clientX - svg.getBoundingClientRect().left;
    let index = 0, best = Infinity;
    state.xs.forEach((value, candidate) => { const distance = Math.abs(value - px); if (distance < best) { best = distance; index = candidate; } });
    hover(index, event);
  };
  if (!plot.kitBound) {
    plot.kitBound = true;
    plot.addEventListener("pointermove", move);
    plot.addEventListener("pointerleave", () => hover(-1, null));
    new ResizeObserver(() => draw()).observe(plot);
  }

  return {
    update(data) { state.data = data; state.hover = -1; draw(); },
    hasData() { return !!(state.data && state.data.t.length); },
    hovering() { return state.hover >= 0; },
  };
}
