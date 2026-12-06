export default function ({ parentElement, data, setStateValue }) {
  const root = parentElement.querySelector(".tl");
  const list = root.querySelector(".tl-list");
  const empty = root.querySelector(".tl-empty");
  const view = root.tl ??= {};
  view.select = setStateValue;

  // 选择事件只绑一次；每次数据到达只比对内容，变了才重建列表。
  if (!view.bound) {
    view.bound = true;
    const pick = target => { const item = target.closest(".tl-item"); if (item) view.select("selected", item.dataset.id); };
    list.addEventListener("click", event => pick(event.target));
    list.addEventListener("keydown", event => {
      if (event.key === "Enter" || event.key === " ") { event.preventDefault(); pick(event.target); }
    });
  }

  empty.hidden = data.items.length > 0;
  empty.textContent = data.items.length ? "" : (data.empty || "");
  const key = JSON.stringify([data.items, data.selected]);
  if (view.key === key) return;
  view.key = key;
  list.replaceChildren(...data.items.map(item => {
    const li = document.createElement("li");
    li.className = `tl-item is-${item.tone}${item.id === data.selected ? " is-selected" : ""}`;
    li.tabIndex = 0;
    li.setAttribute("role", "button");
    li.setAttribute("aria-pressed", String(item.id === data.selected));
    li.dataset.id = item.id;
    li.innerHTML = `<time class="tl-time">${item.time}</time><span class="tl-tag">${item.tag}</span>`
      + `<span class="tl-body"><b>${item.who}</b>${item.text}${item.result ? `<em>${item.result}</em>` : ""}</span>`;
    return li;
  }));
}
