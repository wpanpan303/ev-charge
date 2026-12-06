"""页面共享的运行上下文：API 客户端、统一配置、刷新间隔。由 app.py 创建后传给每个页面。"""
from __future__ import annotations

from dataclasses import dataclass

from ui.feed import Api


@dataclass(frozen=True)
class Context:
    api: Api
    config: dict
    refresh: float
