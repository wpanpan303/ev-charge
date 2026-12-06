"""设计令牌、数字/时间格式规则与自研组件加载器；页面视觉的唯一出口。

只负责“怎么显示”：不取数、不发控制。格式规则来自《前端平台功能与信息架构说明》第 5 节：
功率 1 位小数、电量 3 位小数、比率 1 位小数、差值 2 位小数并带符号。
"""
from __future__ import annotations

from datetime import UTC, datetime
from functools import lru_cache
import html
import math
from pathlib import Path

import streamlit as st

KIT = Path(__file__).resolve().parent / "kit"

INK = "#E6F0F4"
INK2 = "#A9BFCC"
INK3 = "#71889A"
BG0 = "#0B1620"
BG1 = "#101F2C"
BG2 = "#152838"
LINE = "#24404F"
LINE2 = "#1B3242"
TEAL = "#49DAC6"
GREEN = "#5BD98A"
AMBER = "#F3A94B"
RED = "#FF6B6B"
BLUE = "#7FB3E6"
GRAY = "#5D7284"

# 车辆状态色：语义固定，不随页面变化。
STATE_COLORS = {"CHARGING": TEAL, "QUEUED": AMBER, "WAITING": BLUE, "TARGET_MET": GREEN, "EMPTY": "#33475A"}
STATE_LABELS = {"CHARGING": "充电中", "QUEUED": "等待充电", "WAITING": "等待申报", "TARGET_MET": "目标已达"}
# 三策略在“实验与对比”页保持固定映射。
STRATEGY_COLORS = {"equal_share": BLUE, "edf": AMBER, "rolling_lp": GREEN, "asap": GRAY, "auto": TEAL}
STRATEGIES = {
    "rolling_lp": ("两阶段 LP", "按离站时间与剩余电量整体优化，时间宽裕时会主动推迟充电"),
    "edf": ("最早离站优先 EDF", "离站越早分配越多，余量再分给后离站的车辆"),
    "equal_share": ("动态均分", "在站车辆平均分配站点容量，受单车上限约束"),
    "auto": ("自适应 auto", "按容量紧张度在 EDF 与两阶段 LP 之间切换"),
    "asap": ("ASAP 参考", "到达即按上限充电、不设站级限额，只作对照"),
    "fixture_share": ("人工验收均分", "人工三车验收专用，不代表正式策略"),
    "fixture_edf": ("人工验收 EDF", "人工三车验收专用，不代表正式策略"),
}
MODES = {"CLOUD": ("云端调度", "green"), "FALLBACK": ("边缘接管", "amber"), "RESYNC": ("恢复同步", "blue")}
STATUS_LABELS = {"started": "进行中", "resumed": "进行中", "paused": "已暂停", "finished": "已结束"}
DATA_MODES = {"real": "真实历史回放", "fixture": "人工三车验收",
              "synthetic": "模拟场景（合成需求）"}

SANS = '"MiSans","HarmonyOS Sans SC","Source Han Sans SC","Noto Sans SC","PingFang SC","Microsoft YaHei UI","Microsoft YaHei",sans-serif'
MONO = '"IBM Plex Mono","JetBrains Mono","Cascadia Code","SF Mono",Consolas,monospace'
MISSING = "—"


# ------------------------------------------------------------------ 格式规则

def num(value, digits, unit=""):
    """有限数值才格式化；None/NaN/布尔一律显示“—”，不显示假 0。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return MISSING
    return f"{value:.{digits}f}{unit}"


def kw(value):
    return num(value, 1)


def kwh(value):
    return num(value, 3)


def pct(value):
    return num(value, 1)


def pp(value):
    """差值：2 位小数并带符号，例如 +1.91 pp / -0.30 pp。"""
    if value is None or not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        return MISSING
    return f"{value:+.2f} pp"


def epoch(iso):
    """带时区的 ISO 时间 → Unix 秒；解析不了返回 None。"""
    if not isinstance(iso, str) or not iso:
        return None
    try:
        moment = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.timestamp()


_DISPLAY_OFFSET_SECONDS = 0.0


def set_display_offset(seconds: float) -> None:
    """设置仿真时间的显示偏移（模拟场景按北京时间生成，需要 +8h）。"""
    global _DISPLAY_OFFSET_SECONDS
    _DISPLAY_OFFSET_SECONDS = float(seconds or 0.0)


def display_offset() -> float:
    return _DISPLAY_OFFSET_SECONDS


def clock(value, seconds=False):
    """仿真时间统一按 UTC 显示为 MM-DD HH:MM[:SS]；接受 ISO 字符串或 Unix 秒。"""
    if isinstance(value, str):
        value = epoch(value)
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return MISSING
    moment = datetime.fromtimestamp(value + _DISPLAY_OFFSET_SECONDS, UTC)
    return moment.strftime("%m-%d %H:%M:%S" if seconds else "%m-%d %H:%M")


def wall_now():
    return datetime.now(UTC).astimezone().strftime("%H:%M:%S")


def short(run_id, size=8):
    return run_id[:size] if run_id else MISSING


def thin(values, limit):
    """点数超限时返回要保留的下标：按序分桶，每桶留首点、峰值点、末点，功率台阶和尖峰都不会被削掉。"""
    length = len(values)
    if length <= limit:
        return list(range(length))
    size = max(2, -(-length * 3 // limit))
    kept = set()
    for start in range(0, length, size):
        bucket = list(range(start, min(length, start + size)))
        kept.update((bucket[0], bucket[-1], max(bucket, key=lambda index: values[index] or 0)))
    return sorted(kept)


# ------------------------------------------------------------------ 自研组件

@lru_cache(maxsize=None)
def _read(name):
    return (KIT / name).read_text(encoding="utf-8")


@lru_cache(maxsize=None)
def component(name, *scripts):
    """注册 kit/<name>.{html,css}，脚本按“公共库 → 组件逻辑”顺序拼接。"""
    styles = _read("base.css") + _read(f"{name}.css")
    script = "\n".join(_read(item) for item in scripts)
    return st.components.v2.component(f"ev_{name}", html=_read(f"{name}.html"), css=styles, js=script)


def tiles(items):
    """一行摘要数字：items = [(标签, 值, 单位, 说明)]，用 st.markdown 输出，内容不变就不重绘。"""
    cells = "".join(
        f'<div class="ev-tile"><small>{html.escape(label)}</small>'
        f'<div class="ev-tile-value"><b>{html.escape(value)}</b><em>{html.escape(unit)}</em></div>'
        f'<span>{html.escape(hint)}</span></div>'
        for label, value, unit, hint in items)
    st.markdown(f'<div class="ev-tiles">{cells}</div>', unsafe_allow_html=True)


def note(kind, text):
    """页面内提示条：ok / warn / bad / info，语义与全站状态色一致。"""
    st.markdown(f'<div class="ev-note is-{kind}">{html.escape(text)}</div>', unsafe_allow_html=True)


def page(title, lead):
    st.subheader(title)
    st.caption(lead)


def panel_title(title, subtitle=""):
    """卡片标题 + 可选的灰色副标题。"""
    note = f"<small>{html.escape(subtitle)}</small>" if subtitle else ""
    return f'<div class="ev-panel-title">{html.escape(title)}{note}</div>'


def footer():
    st.markdown('<div class="ev-footer">页面只读展示，不启动仿真、不写数据库 · '
                '仿真时间标注（仿真），页面刷新时间标注（实时）</div>', unsafe_allow_html=True)


GLOBAL_CSS = f"""
<style>
:root {{
  --sans: {SANS}; --mono: {MONO};
  --ev-bg0: {BG0}; --ev-bg1: {BG1}; --ev-bg2: {BG2}; --ev-line: {LINE}; --ev-line2: {LINE2};
  --ev-ink: {INK}; --ev-ink2: {INK2}; --ev-ink3: {INK3};
  --ev-teal: {TEAL}; --ev-green: {GREEN}; --ev-amber: {AMBER}; --ev-red: {RED}; --ev-blue: {BLUE}; --ev-gray: {GRAY};
}}
html, body, .stApp, [class*="css"], .stMarkdown, p, li, label, summary {{
  font-family: var(--sans); letter-spacing: .005em;
}}
.stApp {{ background: var(--ev-bg0); color: var(--ev-ink); }}
.stApp > header {{ background: transparent; }}
.block-container {{ padding: 1.4rem 2.2rem 2rem; max-width: none; }}
.stApp [data-testid="stSidebar"] {{ background: var(--ev-bg1); border-right: 1px solid var(--ev-line2); min-width: 15rem; width: 15rem; }}
.stApp [data-testid="stSidebarContent"] {{ display: flex; flex-direction: column; }}
/* 品牌块写在侧栏里默认排在导航下方；这里把它排到导航上方。 */
.stApp [data-testid="stSidebarContent"] > [data-testid="stSidebarUserContent"] {{ order: 0; flex: 0 0 auto; overflow: visible; }}
.stApp [data-testid="stSidebarContent"] > [data-testid="stSidebarHeader"] {{ order: -1; }}
.stApp [data-testid="stSidebarContent"] > [data-testid="stSidebarNav"] {{ order: 1; }}
.stApp [data-testid="stSidebarNavSeparator"] {{ display: none; }}
.stApp [data-testid="stSidebar"] [data-testid="stSidebarContent"] {{ padding-top: 1.1rem; }}
.stApp [data-testid="stSidebarNav"] span[class*="st-emotion"] {{ color: var(--ev-ink3); font-size: .74rem; letter-spacing: .12em; }}
.stApp [data-testid="stSidebarNav"] [data-testid="stSidebarNavLink"] {{
  padding: .42rem .7rem; margin: .1rem 0; border-radius: 8px; color: var(--ev-ink2); font-size: .93rem;
}}
.stApp [data-testid="stSidebarNav"] [data-testid="stSidebarNavLink"]:hover {{
  background: var(--ev-bg2); color: var(--ev-ink);
}}
.stApp [data-testid="stSidebarNav"] [data-testid="stSidebarNavLink"][aria-current="page"] {{
  background: linear-gradient(90deg, #49dac629, #49dac610); color: var(--ev-teal);
  box-shadow: inset 2px 0 0 var(--ev-teal);
}}
.stApp h3[data-testid="stHeaderWidgets"], .stApp h3, .stApp [data-testid="stHeadingWithActionElements"] h3 {{
  font-size: 1.5rem; font-weight: 700; letter-spacing: .01em; padding-top: .2rem; color: var(--ev-ink);
}}
.stApp h3::after {{ content: ""; display: block; width: 2.4rem; height: 3px; margin-top: .5rem;
  border-radius: 2px; background: var(--ev-teal); }}
.ev-brand {{ padding: .2rem .8rem 1rem; border-bottom: 1px solid var(--ev-line2); margin-bottom: .8rem; }}
.ev-brand b {{ display: block; font-size: 1.02rem; color: var(--ev-ink); letter-spacing: .02em; }}
.ev-brand span {{ display: block; margin-top: .2rem; font-size: .76rem; color: var(--ev-ink3); }}
.ev-brand code {{ font-family: var(--mono); color: var(--ev-teal); font-size: .74rem; }}
.ev-tiles {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(11.5rem, 1fr)); gap: .8rem; }}
.ev-tile {{ background: var(--ev-bg1); border: 1px solid var(--ev-line2); border-radius: 14px; padding: .85rem 1rem .8rem; min-width: 0; }}
.ev-tile small {{ display: block; font-size: .78rem; color: var(--ev-ink2); }}
.ev-tile-value {{ display: flex; align-items: baseline; gap: .35rem; margin: .25rem 0 .1rem; }}
.ev-tile-value b {{ font-family: var(--mono); font-variant-numeric: tabular-nums; font-size: 1.9rem; font-weight: 600;
  line-height: 1.15; color: var(--ev-ink); }}
.ev-tile-value em {{ font-style: normal; font-size: .86rem; color: var(--ev-ink2); }}
.ev-tile span {{ display: block; font-size: .74rem; color: var(--ev-ink3); line-height: 1.35; }}
.ev-tile.is-accent b {{ color: var(--ev-teal); }}
.ev-note {{ padding: .6rem .9rem; border-radius: 10px; font-size: .9rem; border: 1px solid; margin: .2rem 0 .9rem; }}
.ev-note.is-ok {{ border-color: #5bd98a55; background: #5bd98a14; color: #B9F0CE; }}
.ev-note.is-warn {{ border-color: #f3a94b66; background: #f3a94b16; color: #FFD9A3; }}
.ev-note.is-bad {{ border-color: #ff6b6b66; background: #ff6b6b18; color: #FFB3B3; }}
.ev-note.is-info {{ border-color: #7fb3e655; background: #7fb3e614; color: #C9E2F8; }}
.ev-footer {{ margin-top: 2.2rem; padding-top: .8rem; border-top: 1px solid var(--ev-line2); font-size: .74rem; color: var(--ev-ink3); }}
.ev-panel-title {{ font-size: .95rem; font-weight: 600; color: var(--ev-ink); margin: .2rem 0 .5rem; }}
.ev-panel-title small {{ font-weight: 400; color: var(--ev-ink3); margin-left: .5rem; font-size: .8rem; }}
.ev-chips {{ display: flex; flex-wrap: wrap; gap: .35rem .5rem; padding-top: .1rem; }}
.ev-chips span {{ display: inline-flex; align-items: center; gap: .4rem; padding: .2rem .6rem; border-radius: 999px;
  border: 1px solid var(--ev-line2); background: var(--ev-bg1); font-size: .8rem; color: var(--ev-ink2); }}
.ev-chips i {{ width: .5rem; height: .5rem; border-radius: 50; }}
.ev-chips b {{ font-weight: 600; color: var(--ev-ink); font-family: var(--mono); }}
.ev-recents {{ display: grid; gap: .35rem; }}
.ev-recent {{ display: grid; grid-template-columns: 8.2rem 7.4rem minmax(0, 1fr); align-items: center; gap: .8rem;
  padding: .45rem .8rem; border-radius: 10px; border: 1px solid var(--ev-line2); background: var(--ev-bg1); font-size: .86rem; }}
.ev-recent time {{ font-family: var(--mono); color: var(--ev-ink2); font-size: .82rem; }}
.ev-recent-tag {{ justify-self: start; padding: .1rem .55rem; border-radius: 999px; font-size: .74rem; font-weight: 600; border: 1px solid; white-space: nowrap; }}
.ev-recent-tag.is-warn {{ color: var(--ev-amber); border-color: #f3a94b8c; background: #f3a94b16; }}
.ev-recent-tag.is-bad {{ color: var(--ev-red); border-color: #ff6b6b8c; background: #ff6b6b18; }}
.ev-recent-tag.is-muted {{ color: var(--ev-ink2); border-color: var(--ev-line); background: var(--ev-bg2); }}
.ev-conclusion {{ padding: .6rem .9rem; border-left: 3px solid var(--ev-teal); border-radius: 0 10px 10px 0;
  background: #49dac612; color: var(--ev-ink); font-size: .92rem; line-height: 1.5; }}
.ev-strategy {{ padding: .75rem .95rem; border-radius: 10px; border: 1px solid var(--ev-line2); background: var(--ev-bg0); }}
.ev-strategy b {{ display: block; font-size: 1.25rem; color: var(--ev-teal); }}
.ev-strategy span {{ display: block; margin-top: .25rem; font-size: .82rem; color: var(--ev-ink2); line-height: 1.5; }}
.ev-source {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(9.5rem, 1fr)); gap: .6rem .9rem;
  padding: .85rem 1rem; border: 1px solid var(--ev-line2); border-radius: 14px; background: var(--ev-bg1); }}
.ev-source div small {{ display: block; font-size: .74rem; color: var(--ev-ink3); }}
.ev-source div b {{ display: block; margin-top: .15rem; font-family: var(--mono); font-weight: 600; font-size: 1.05rem;
  color: var(--ev-ink); word-break: break-all; }}
.ev-source div.full {{ grid-column: 1 / -1; }}
.ev-facts {{ display: grid; grid-template-columns: auto minmax(0, 1fr); gap: .3rem 1rem; margin: .4rem 0 .9rem; font-size: .88rem; }}
.ev-facts dt {{ color: var(--ev-ink3); }}
.ev-facts dd {{ margin: 0; font-family: var(--mono); color: var(--ev-ink); word-break: break-all; }}
.stApp [data-testid="stCaptionContainer"] {{ color: var(--ev-ink3); }}
.stApp [data-testid="stMetric"] {{ background: var(--ev-bg1); border: 1px solid var(--ev-line2); border-radius: 12px;
  padding: .7rem .95rem; }}
.stApp [data-testid="stMetricValue"] {{ font-family: var(--mono); color: var(--ev-ink); }}
.stApp [data-testid="stVerticalBlockBorderWrapper"] {{ border-color: var(--ev-line2); background: var(--ev-bg1);
  border-radius: 14px; }}
.stApp [data-testid="stDataFrame"] {{ border: 1px solid var(--ev-line2); border-radius: 10px; background: var(--ev-bg1); }}
.stApp [data-testid="stButton"] > button, .stApp [data-testid="stBaseButton-secondary"] {{
  background: var(--ev-bg2); color: var(--ev-ink); border: 1px solid var(--ev-line); border-radius: 8px;
  font-weight: 500;
}}
.stApp [data-testid="stButton"] > button:hover {{ border-color: var(--ev-teal); color: var(--ev-teal); }}
.stApp [data-testid="stBaseButton-primary"] {{ background: var(--ev-teal); color: #06222B; border: 0; border-radius: 8px;
  font-weight: 700; }}
.stApp [data-testid="stBaseButton-primary"]:hover {{ filter: brightness(1.08); color: #06222B; }}
.stApp [data-testid="stBaseButton-primary"]:disabled {{ background: #49dac633; color: #A9BFCC; }}
/* 禁用态仍看得出是按钮：保留边框、降低透明度，并去掉悬停变色。 */
.stApp button[data-testid="stBaseButton-secondary"]:disabled, .stApp button[data-testid="stFormSubmitButton"]:disabled {{
  opacity: .72; border: 1px solid var(--ev-line); color: var(--ev-ink3); background: var(--ev-bg1); cursor: not-allowed; }}
.stApp button[data-testid="stBaseButton-secondary"]:disabled:hover {{ color: var(--ev-ink3); border-color: var(--ev-line); }}
.stApp [data-testid="stMetricDelta"] svg {{ display: none; }}
.stApp div[data-testid="stAlert"] {{ border-radius: 10px; }}
.stApp [data-testid="stPills"], .stApp [data-testid="stSegmentedControl"] {{ background: var(--ev-bg1); border-color: var(--ev-line2); }}
.stApp [data-testid="stFormSubmitButton"] > button {{ border-radius: 8px; }}
::selection {{ background: #49dac655; }}
.stApp ::-webkit-scrollbar {{ width: 10px; height: 10px; }}
.stApp ::-webkit-scrollbar-thumb {{ background: #2a4759; border-radius: 8px; border: 2px solid var(--ev-bg0); }}
@media (max-width: 768px) {{ .block-container {{ padding: 1rem .9rem 1.5rem; }} }}
</style>
"""


def apply_theme():
    st.html(GLOBAL_CSS)
