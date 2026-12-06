"""显式控制：开始 / 暂停 / 继续 / 结束、容量调整、断云注入。

页面刷新只发 GET；唯一的写动作来自按钮，且每个按钮旁都写明后果。
状态机和原 Streamlit 版一致：点击后先入队，再向云端 POST；202/503 表示仍在等边缘确认，下一拍继续问。
"""
from __future__ import annotations

from uuid import uuid4

import requests
import streamlit as st

CONSEQUENCE = {
    "start": "开始后仿真时钟从首个事件推进",
    "pause": "暂停会停止当前供电",
    "resume": "继续后从暂停时刻恢复供电",
    "finish": "结束会重置仿真时钟，本次运行不可再继续",
    "capacity": "下个决策点生效",
    "cloud-link": "期间由边缘本地 EDF 接管",
}


def send(api, path, label, run_id=None, **options):
    """点击按钮时调用：登记待发请求，并在同一次运行里立即尝试发送。"""
    st.session_state.pending = {"path": path, "label": label, "body": {"run_id": run_id, "request_id": uuid4().hex, **options}}
    st.session_state.result = None
    st.session_state.control_sent_on_click = True
    poll(api)


def poll(api):
    """有待发请求时向云端 POST；网络未通就保留到下一拍。"""
    pending = st.session_state.get("pending")
    if not pending:
        return
    try:
        response = api.post(pending["path"], pending["body"])
        if response.status_code in {202, 503}:
            return
        response.raise_for_status()
        result = response.json()
        st.session_state.result = (bool(result["accepted"]), describe(pending, result))
    except (requests.ConnectionError, requests.Timeout):
        return
    except requests.RequestException as exc:
        st.session_state.result = (False, f"{pending['label']} · {exc}")
    st.session_state.pending = None


def describe(pending, result):
    label, body, reason = pending["label"], pending["body"], result.get("reason")
    if not result.get("accepted"):
        return f"{label}未生效 · {reason}"
    if pending["path"] == "/site/capacity":
        return f"边缘已确认：站点容量调整为 {body['capacity_kw']:g} kW。"
    if pending["path"] == "/site/cloud-link":
        return f"边缘已确认断云，持续 {body['duration_sim_seconds']} 仿真秒。"
    return f"{label} · {reason}"


def cancel_wait():
    st.session_state.pending = None


def show_feedback():
    """控制回执：等待中显示可停止的提示，已返回显示成功或失败。"""
    if pending := st.session_state.get("pending"):
        st.info(f"等待边缘确认 · {pending['label']}", icon=":material/hourglass_top:")
        st.button("停止等待", on_click=cancel_wait, key="cancel_wait")
    if result := st.session_state.get("result"):
        if result[0]:
            st.success(result[1], icon=":material/check_circle:")
        else:
            st.error(result[1], icon=":material/error:")


def blocked(state, api_down=False):
    """控制禁用条件：API 断开、有请求在等、边缘离线。"""
    return bool(api_down or st.session_state.get("pending") or not state["edge_online"])


def is_running(state):
    run_id = state["run_id"]
    return bool(run_id and state["status"] != "finished"
                and (not state["edge_run_known"] or state["edge_run_id"] == run_id))


def run_controls(api, state, *, api_down=False, export=False, key=""):
    """回放控制条：开始 / 暂停或继续 / 结束（/ 导出运行包）。"""
    disabled, running, run = blocked(state, api_down), is_running(state), current_run(state)
    columns = st.columns(4 if export else 3)
    columns[0].button("开始运行", type="primary", key=f"{key}start",
                      on_click=send, args=(api, "/runs/start", "开始运行"),
                      disabled=disabled or running, help=CONSEQUENCE["start"])
    if state["status"] == "paused":
        columns[1].button("继续", key=f"{key}resume", on_click=send, args=(api, "/runs/pause?resume=true", "继续运行", run),
                          disabled=disabled, help=CONSEQUENCE["resume"])
    else:
        columns[1].button("暂停", key=f"{key}pause", on_click=send, args=(api, "/runs/pause", "暂停", run),
                          disabled=disabled or not running, help=CONSEQUENCE["pause"])
    columns[2].button("结束", key=f"{key}finish", on_click=send, args=(api, "/runs/finish", "结束", run),
                      disabled=disabled or not running, help=CONSEQUENCE["finish"])
    if export:
        if run and not api_down:
            columns[3].link_button("导出运行包", f"{api.base}/runs/{run}/export",
                                   icon=":material/download:", help="下载配置 + 哈希 + 日志 + 指标")
        else:
            columns[3].button("导出运行包", disabled=True, key=f"{key}export")
    return disabled, running


def current_run(state):
    return state["run_id"]
