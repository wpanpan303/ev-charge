export default function ({ parentElement, data }) {
  const root = parentElement.querySelector(".pt");
  const body = root.querySelector(".pt-body");
  const empty = root.querySelector(".pt-empty");
  const view = root.pt ??= { open: null, drawn: new Set() };
  empty.hidden = data.rows.length > 0;
  empty.textContent = data.rows.length ? "" : (data.empty || "");

  const key = JSON.stringify(data.rows);
  if (view.key !== key) {
    view.key = key;
    view.drawn.clear();
    body.replaceChildren(...data.rows.flatMap(row => {
      const item = document.createElement("div");
      item.className = "pt-row";
      item.tabIndex = 0;
      item.setAttribute("role", "button");
      item.dataset.id = row.id;
      item.style.setProperty("--cell", row.color);
      item.innerHTML = `<span class="pt-veh"><i></i><b>${row.vehicle}</b></span><span class="pt-state">${row.state}</span>`
        + `<span class="pt-num">${row.power}</span><span class="pt-num">${row.limit}</span>`
        + `<span class="pt-share"><i style="--w:${row.share.toFixed(1)}%"></i><em>${row.share_text}</em></span>`
        + `<span class="pt-num">${row.remaining}</span><span class="pt-time">${row.departure}</span><span class="pt-more"></span>`;
      const detail = document.createElement("div");
      detail.className = "pt-detail";
      detail.hidden = true;
      detail.dataset.detail = row.id;
      return [item, detail];
    }));
  }
  if (!data.rows.some(row => row.id === view.open)) view.open = null;
  for (const item of body.children) {
    const open = item.dataset.id === view.open || item.dataset.detail === view.open;
    item.hidden = item.dataset.detail ? !open : false;
    if (item.dataset.id) {
      item.classList.toggle("is-open", open);
      item.setAttribute("aria-expanded", String(open));
    }
  }
  // 展开时才画该车的功率历史小图，折叠的不占渲染开销。
  const row = data.rows.find(item => item.id === view.open);
  if (row && !view.drawn.has(row.id)) {
    view.drawn.add(row.id);
    const detail = body.querySelector(`[data-detail="${row.id}"]`);
    detail.innerHTML = `<div><svg class="pt-spark"><defs><linearGradient id="pt-fill" x1="0" y1="0" x2="0" y2="1">`
      + `<stop offset="0" stop-color="#49DAC6" stop-opacity=".34"></stop><stop offset="1" stop-color="#49DAC6" stop-opacity=".02"></stop>`
      + `</linearGradient></defs></svg><div class="pt-spark-note"></div></div>`
      + `<div><p class="pt-why">${row.why}</p><dl class="pt-facts">${row.facts.map(([name, value]) => `<div><dt>${name}</dt><dd>${value}</dd></div>`).join("")}</dl></div>`;
    const svg = detail.querySelector("svg");
    const draw = () => {
      const width = detail.clientWidth || 600, height = 100, left = 6, right = 6, top = 12, bottom = 18;
      svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
      for (const child of [...svg.querySelectorAll("path, line, text")]) child.remove();
      const history = row.history;
      if (history.length < 2) return;
      const t0 = history[0][0], span = Math.max(60, history[history.length - 1][0] - t0);
      const topValue = Math.max(row.limitValue || 0, ...history.map(point => point[1])) * 1.15 || 1;
      const x = time => left + (time - t0) / span * (width - left - right);
      const y = value => top + (1 - value / topValue) * (height - top - bottom);
      const path = history.map(([time, value], index) => `${index ? "L" : "M"}${x(time).toFixed(1)},${y(value).toFixed(1)}`).join("");
      const add = (name, attrs, text) => {
        const node = document.createElementNS("http://www.w3.org/2000/svg", name);
        for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
        if (text != null) node.textContent = text;
        svg.appendChild(node);
        return node;
      };
      add("path", { class: "area", d: `${path}L${x(history[history.length - 1][0])},${y(0)}L${x(t0)},${y(0)}Z` });
      add("path", { class: "line", d: path });
      if (row.limitValue) {
        add("line", { class: "limit", x1: left, x2: width - right, y1: y(row.limitValue), y2: y(row.limitValue) });
        add("text", { x: left + 2, y: y(row.limitValue) - 3 }, `单车上限 ${row.limitValue.toFixed(1)} kW`);
      }
      add("text", { x: left, y: height - 5 }, row.range[0]);
      const end = add("text", { x: width - right, y: height - 5, "text-anchor": "end" }, row.range[1]);
      detail.querySelector(".pt-spark-note").textContent = "";
    };
    requestAnimationFrame(draw);
  }
}
