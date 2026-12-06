"""Read-only browser for the cloud's SQLite tables."""

import requests
import streamlit as st


TABLES = {
    "runs": "运行批次",
    "records": "业务记录",
    "controls": "控制请求与回执",
    "journal": "已接收日志",
    "journal_progress": "日志同步进度",
}
KINDS = {
    "snapshot": "公开快照", "execution": "设备执行", "command": "调度计划",
    "ack": "执行回执", "event": "运行事件", "session": "离站结算", "solver": "求解记录",
}


def render_database(get, current_run, *, heading=True):
    if heading:
        st.subheader("SQLite 数据记录")
        st.caption("查看云端已落库的数据。业务记录显示时间、功率、容量等摘要字段。")
    else:
        st.markdown('<div class="ev-panel-title">数据记录浏览<small>按运行 ID + 记录类型分页查看已落库数据</small></div>',
                    unsafe_allow_html=True)
    left, middle, right = st.columns(3)
    table = left.selectbox("数据表", TABLES, format_func=lambda name: f"{TABLES[name]} · {name}")
    scope = middle.selectbox("运行范围", ["全部运行", "当前运行", "按运行 ID"],
                             index=1 if current_run else 0)
    limit = right.selectbox("每页行数", [25, 50, 100])
    run_id = current_run if scope == "当前运行" else None
    if scope == "按运行 ID":
        run_id = st.text_input("运行 ID", placeholder="可在 runs 表中复制").strip()
    if scope != "全部运行" and not run_id:
        st.info("请输入运行 ID。" if scope == "按运行 ID" else "当前尚无运行。")
        return
    kind = None
    if table == "records":
        kind = st.selectbox("记录类型", [None, *KINDS], format_func=lambda key: KINDS.get(key, "全部类型"))

    query = (table, run_id, kind, limit)
    stored = st.session_state.get("database_page")
    if not stored or stored[0] != query:
        stored = (query, 1, None)
    _, page, result = stored
    if result is None:
        try:
            result = get(f"/database/tables/{table}", run_id=run_id, kind=kind, page=page, limit=limit)
            page = result["page"]
        except requests.RequestException as exc:
            st.error("读取失败。请检查运行 ID。" if exc.response is not None and exc.response.status_code == 422
                     else "暂时无法读取 SQLite 数据，请确认云端 API 已启动后刷新。")
    st.session_state.database_page = (query, page, result)

    def load_page(next_page):
        st.session_state.database_page = (query, next_page, None)

    previous, following, refresh = st.columns([1, 1, 2])
    has_next = result is not None and result["total"] > page * limit
    previous.button("上一页", disabled=page <= 1, on_click=load_page, args=(page - 1,))
    following.button("下一页", disabled=not has_next, on_click=load_page, args=(page + 1,))
    refresh.button("刷新数据", on_click=load_page, args=(page,))
    if result is None:
        return
    pages = max(1, (result["total"] + limit - 1) // limit)
    st.caption(f"第 {page} / {pages} 页 · 共 {result['total']} 条")
    if result["rows"]:
        st.dataframe({name: [row[name] for row in result["rows"]] for name in result["columns"]},
                     hide_index=True, width="stretch")
    else:
        st.info("当前筛选条件下没有记录。")
