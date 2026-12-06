export default function ({ parentElement, data, setTriggerValue }) {
  const root = parentElement.querySelector(".sb");
  const view = root.sb ??= {};
  view.mode = data.mode;
  view.trigger = setTriggerValue;

  // 监听只绑一次：之后每次数据到达都只改文本和类名，不重建 DOM，所以不闪烁。
  if (!view.bound) {
    view.bound = true;
    root.querySelector(".sb-mode").addEventListener("click", () => {
      if (view.mode) view.trigger("go_events", view.mode);
    });
  }

  const text = (element, value) => { if (element && element.textContent !== value) element.textContent = value; };
  const lamps = { mqtt: ["已连接", "断开"], cloud: ["可达", "不可达"], edge: ["在线", "心跳丢失"] };
  for (const [key, [on, off]] of Object.entries(lamps)) {
    const lamp = root.querySelector(`[data-k="${key}"]`);
    const live = data[key] === true;
    lamp.classList.toggle("on", live);
    text(lamp.querySelector("em"), live ? on : off);
  }

  const mode = root.querySelector(".sb-mode");
  mode.dataset.mode = data.mode || "NONE";
  text(mode, data.mode || "等待运行");
  for (const [field, value] of Object.entries(data.fields)) text(root.querySelector(`[data-f="${field}"]`), value);
}
