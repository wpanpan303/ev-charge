session-id: 20261206-1458

## 2026-12-06 前端平台交付（D:\ev-charge-c2 worktree）

- 需求来源：`D:\大三上 传感网与物联网\前端平台功能与信息架构说明.md`。三层九页 P1–P9，页面只读，写动作必须显式按钮并注明后果；双时钟（仿真）/（实时）；三种空态文案；状态语义固定 CLOUD/FALLBACK/RESYNC、WAITING/QUEUED/CHARGING/TARGET_MET；数字格式功率 1 位、电量 3 位、比率 1 位、差值 2 位带符号 pp；3D 车位不得删且缺依赖降级为 2D。
- 技术决策：保留 Streamlit 1.67 壳（`st.navigation` 字典分组 + `@st.fragment` 局部刷新 + `st.components.v2.component` 自研组件），关键视觉全部改自研 SVG/Canvas，避免团队架构割裂。站点模型改为纯 Python 盒体导出，本机无 PyBullet 也能渲染 3D；2D 网格与 3D 同信息同交互。策略切换只读：后端没有“换策略重启”接口，页面如实说明。
- 完成：新建 `ui/kit.py`、`ui/kit/*`（状态条/表盘双轴曲线/功率曲线/车位场景/功率表/事件时间线）、`ui/feed.py`、`ui/controls.py`、`ui/nav.py`、`ui/context.py`、`ui/events_model.py` 及 P1–P8 视图；重写 `ui/app.py`、`ui/station_model.py`、`ui/power_view.py`、`ui/station_view.py`；`free_scenario_view.py` 加北京时间标识；删除旧 `ui/station.{html,css,js}`、`ui/b28_view.py`、`ui/gauge_view.py`。
- 修复：`feed._cached` 未定义 key；配置页“注入断云”缺 on_click、容量按钮传 None；右轴单位与刻度重叠；Plotly 三位数刻度在 1440 宽被裁；裁剪事件文案重复无信息；车辆功率/目标电量小数位不符规范；事件详情在无曲线时索引越界；导出卡逐个生成 ZIP 拖慢首屏（改为只量当前选中运行）。
- 验证：全量 `pytest` 367 passed / 4 skipped / 284 subtests；逐页 AppTest 8/8 无异常；1920×1080 与 1440×900 九页截图；在隔离栈上用浏览器真点按钮完成场景 1/2/3：开始→CLOUD、容量 60→20 kW（30 条裁剪回执）、断云→FALLBACK/RESYNC/CLOUD；收尾结束运行。截图在 `runs/ui_shots/`，审查报告在 `runs/review/code_review_report.md`。
- 注意：8000 端口演示栈在验证期间由用户/演示脚本占用（14:09、14:18 两次非我方启动），因此控制验证另起隔离栈（独立 MQTT/API/DB/日志），未触碰用户运行。
- 代码审查：静态工具 28 条“严重”全为 `key=` 误判为密钥，21 条“空指针风险”为启发式误报；人工复核后修复 3 处真实健壮性/性能问题。
