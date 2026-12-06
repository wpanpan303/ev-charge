"""Streamlit 壳：按《前端平台功能与信息架构说明》组织三层九页。

L1 运行态（秒级刷新）  总览大屏 / 站级拓扑 / 功率分配
L2 分析态（按需刷新）  运行记录 / 实验与对比 / 异常与事件
L3 操作态（显式按钮）  运行配置 / 场景编辑 / 数据与导出

页面刷新只发 GET；唯一的写动作来自按钮，定义在 ui/controls.py。
"""
from __future__ import annotations

import sys

import streamlit as st

from src.common.config import load_config
from src.common.entrypoint import check_only_main
from ui import (config_view, data_view, events_view, experiments_view, free_scenario_view, kit, nav, overview_view,
                power_view, runs_view, station_page)
from ui.context import Context
from ui.feed import Api

TITLE = "园区充电调度平台"


def build_context() -> Context:
    config = load_config()
    api = Api(f"http://{config['api']['host']}:{config['api']['port']}")
    return Context(api=api, config=config, refresh=float(config["dashboard"]["refresh_wall_seconds"]))


def bind(page, ctx: Context):
    """st.Page 需要无参可调用对象；这里把共享上下文闭包进去。"""
    return lambda: page.render(ctx)


def render_app():
    ctx = build_context()
    st.set_page_config(page_title=TITLE, page_icon=":material/ev_station:", layout="wide",
                       initial_sidebar_state="expanded")
    kit.apply_theme()

    with st.sidebar:
        st.markdown(
            '<div class="ev-brand"><b>园区充电调度平台</b>'
            '<span>云端 · 边缘 · 设备 三方闭环 / 只读展示</span>'
            f'<code>{ctx.api.base}</code></div>', unsafe_allow_html=True)

    nav.register({
        "overview": st.Page(bind(overview_view, ctx), title=overview_view.TITLE, url_path="overview",
                            icon=":material/dashboard:", default=True),
        "station": st.Page(bind(station_page, ctx), title=station_page.TITLE, url_path="station",
                           icon=":material/grid_view:"),
        "power": st.Page(bind(power_view, ctx), title=power_view.TITLE, url_path="power", icon=":material/bolt:"),
        "runs": st.Page(bind(runs_view, ctx), title=runs_view.TITLE, url_path="runs", icon=":material/history:"),
        "experiments": st.Page(bind(experiments_view, ctx), title=experiments_view.TITLE, url_path="experiments",
                               icon=":material/bar_chart:"),
        "events": st.Page(bind(events_view, ctx), title=events_view.TITLE, url_path="events",
                          icon=":material/notification_important:"),
        "config": st.Page(bind(config_view, ctx), title=config_view.TITLE, url_path="config", icon=":material/tune:"),
        "scenario": st.Page(lambda: free_scenario_view.render_free_scenario(ctx.config),
                            title="场景编辑（自由仿真）", url_path="scenario", icon=":material/add_road:"),
        "data": st.Page(bind(data_view, ctx), title=data_view.TITLE, url_path="data", icon=":material/download:"),
    })
    # 左侧一级平铺九项，按三层分组；总览大屏为默认落地页。
    st.navigation({
        "运行态": [nav.PAGES["overview"], nav.PAGES["station"], nav.PAGES["power"]],
        "分析态": [nav.PAGES["runs"], nav.PAGES["experiments"], nav.PAGES["events"]],
        "操作态": [nav.PAGES["config"], nav.PAGES["scenario"], nav.PAGES["data"]],
    }).run()


if __name__ == "__main__":
    if "--check-config" in sys.argv:
        check_only_main("检查 Streamlit 的统一配置")
    else:
        render_app()
