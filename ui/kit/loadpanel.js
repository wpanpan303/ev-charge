function kitGauge(panel) {
  const svg = panel.querySelector("svg");
  const track = svg.querySelector(".track"), value = svg.querySelector(".value"), ticks = svg.querySelector(".ticks");
  const number = svg.querySelector(".num"), zone = panel.querySelector(".lp-zone");
  const cap = panel.querySelector(".lp-cap"), at = panel.querySelector(".lp-at");
  const START = 225, SWEEP = 270, COMFORT = .8, FULL = .95;
  const COLORS = { full: "#FF6B6B", high: "#F3A94B", comfort: "#5BD98A", idle: "#5D7284" };
  const ZONES = { full: "接近满载", high: "偏高", comfort: "舒适", idle: "等待执行报告" };
  const point = (deg, radius = 80) => {
    const radian = deg * Math.PI / 180;
    return [110 + radius * Math.sin(radian), 96 - radius * Math.cos(radian)];
  };
  const arc = (from, to) => {
    const [x0, y0] = point(from), [x1, y1] = point(to);
    return `M${x0.toFixed(2)},${y0.toFixed(2)}A80,80,0,${to - from > 180 ? 1 : 0},1,${x1.toFixed(2)},${y1.toFixed(2)}`;
  };

  // 刻度只画一次：三档色带（舒适 / 偏高 / 接近满载）与 0、80%、95% 刻度。
  if (!track.childElementCount) {
    [[0, COMFORT, "#5bd98a40"], [COMFORT, FULL, "#f3a94b4a"], [FULL, 1, "#ff6b6b52"]].forEach(([from, to, color], index) =>
      KIT.node("path", { d: arc(START + SWEEP * from + (index ? 1.6 : 0), START + SWEEP * to - (index < 2 ? 1.6 : 0)), stroke: color }, track));
    [[0, "0"], [COMFORT, "80%"], [FULL, "95%"]].forEach(([ratio, label]) => {
      const [x, y] = point(START + SWEEP * ratio, 99);
      KIT.node("text", { x, y: y + 4, "text-anchor": "middle" }, ticks).textContent = label;
    });
    value.setAttribute("d", arc(START, START + SWEEP));
  }

  return {
    show(sample = {}, moment = "") {
      const power = sample.power, capacity = sample.capacity ?? 0;
      const ratio = capacity > 0 && power != null ? Math.min(1, Math.max(0, power / capacity)) : 0;
      const level = !(capacity > 0) || power == null ? "idle" : ratio >= FULL ? "full" : ratio >= COMFORT ? "high" : "comfort";
      value.style.strokeDasharray = `${(ratio * 100).toFixed(2)} 100`;
      value.style.stroke = COLORS[level];
      number.textContent = KIT.fixed(power, 1);
      if (zone.dataset.zone !== level) zone.dataset.zone = level;
      const label = zone.querySelector("span");
      if (label.textContent !== ZONES[level]) label.textContent = ZONES[level];
      at.hidden = !moment;
      if (at.textContent !== `回看 ${moment}（仿真）`) at.textContent = `回看 ${moment}（仿真）`;
    },
    context(text) { if (cap.textContent !== text) cap.textContent = text; },
  };
}

export default function ({ parentElement, data }) {
  const root = parentElement.querySelector(".lp");
  const view = root.lp ??= {};
  view.live = data.live;
  view.gauge ??= kitGauge(root.querySelector(".lp-gauge"));
  view.chart ??= kitChart(root.querySelector(".kc"), (hovered) => {
    // 悬浮曲线时表盘显示该时刻的值；移开后回到实时值。
    view.gauge.show(hovered ? { power: hovered.p, capacity: hovered.c } : view.live,
      hovered ? KIT.clock(hovered.t, true) : "");
  });
  const legend = root.querySelector('[data-f="count"]');
  if (legend.textContent !== data.series.countUnit) legend.textContent = data.series.countUnit;
  view.chart.update(data.series);
  if (!view.chart.hovering()) view.gauge.show(view.live, "");
  view.gauge.context(data.context);
}
