# 项目长期记忆（ev-charge 前端平台）

## Glossary 术语表
状态语义 | 规范名称 | 定义 | 记录日期
CLOUD | 云端调度 | 边缘按云端下发且通过校验的计划执行 | 2026-12-06
FALLBACK | 边缘接管 | 云链路不可用时由本地受限策略继续 | 2026-12-06
RESYNC | 恢复同步 | 先上报当前状态再补传历史记录 | 2026-12-06
WAITING | 等待申报 | 车辆尚未申报目标与离站时间 | 2026-12-06
QUEUED | 等待充电 | 在位未分到功率（LP 也可能主动推迟） | 2026-12-06
CHARGING | 充电中 | 实际功率 > 0 | 2026-12-06
TARGET_MET | 目标已达 | 已交付达到本次目标，停止供电 | 2026-12-06

## 关键决策
- 2026-12-06 前端壳继续用 Streamlit（团队架构与 AppTest 兼容），视觉走 `st.components.v2` 自研组件；不用 React 另起前端。
- 2026-12-06 3D 车位场景用纯 Python 几何导出替代 PyBullet 依赖；缺模型自动 2D，交互等价。
- 2026-12-06 调度策略只读：后端无换策略重启接口，不做假按钮。
- 2026-12-06 页面写动作集中在 `ui/controls.py`，刷新只发 GET；每个按钮写明后果。

## Known Issues（Lessons Learned）
- 静态审查工具会把 `key="..."` 误判为硬编码密钥，把可选变量误报为空指针；需人工复核后再处理。
- Streamlit 1.67 没有 `st.NavItem`；分组导航用 `st.navigation({分组名: [st.Page, ...]})`。
- 无头 Chrome 的 `--screenshot` 会在 WebSocket 连通前拍照；验证要用 CDP 真实等待（`runs/ui_shot.py`）。
