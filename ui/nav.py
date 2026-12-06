"""导航注册表：三层九页，最多两层；总览大屏为默认落地页。页面之间跳转统一走 go()。"""
from __future__ import annotations

import streamlit as st

PAGES: dict[str, st.Page] = {}


def register(pages: dict[str, st.Page]):
    PAGES.clear()
    PAGES.update(pages)


def go(key: str, **state):
    """跳到指定页面，并可顺带写入该页要读取的会话状态。"""
    for name, value in state.items():
        st.session_state[name] = value
    st.switch_page(PAGES[key])
