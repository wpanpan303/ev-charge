# 园区充电桩有序充电调度平台 · Web 前端

Vue 3 + TypeScript + Vite + Vue Router + Pinia + ECharts。数据来自已在运行的 FastAPI 后端
（`http://127.0.0.1:8000`），**前端不写死任何后端地址**，统一走 `/api` 前缀由 Vite 代理转发。

## 启动

```bash
cd web
npm install
npm run dev            # http://localhost:5173
```

后端先跑起来（Python 3.13 venv：`D:\ev-charge\.venv`），前端才有真实数据。

| 命令 | 作用 |
| --- | --- |
| `npm run dev` | 开发服务器，5173 端口，`/api` 代理到 127.0.0.1:8000 |
| `npm run dev:mock` | mock 模式（`--mode mock`），不依赖后端，右上角显示 `MOCK` 徽标 |
| `npm run build` | 类型检查 + 生产构建到 `dist/` |
| `npm run preview` | 预览 `dist/`，同样带 `/api` 代理 |

`VITE_USE_MOCK=1 npm run dev` 与 `.env.mock` 等效，二者都会启用 mock。

## 代理与 CORS

后端没有配置 CORS，所以浏览器端一律请求相对路径 `/api/...`：

```
/api/state  →  http://127.0.0.1:8000/state
```

代理写在 `vite.config.ts` 的 `server.proxy` 与 `preview.proxy` 里，`rewrite` 去掉 `/api` 前缀。
**不要在前端写死 `http://127.0.0.1:8000`**，也不要给后端加 CORS —— 换环境时只改代理一处。

## 目录

```
web/
  public/data/b_28d_summary.json   28 天静态汇总（实验页用，不依赖后端）
  src/
    api/http.ts        fetch 封装：8~15s 超时、错误归一化、mock 分流
    api/types.ts       与后端字段一一对应（不做驼峰改造）
    api/endpoints.ts   各接口函数 + 控制类 POST + 导出 URL
    stores/live.ts     /state 1.5s 轮询、/health 10s、曲线 30s、切换期功率沿用
    composables/useMonitor.ts  监控页 attach/detach 轮询
    components/        AppShell / StatusBar / KpiCards / LoadGauge / PowerChart /
                       StationGrid / StationDetail / VehicleTable / EventTimeline /
                       EmptyState / ErrorBanner / SeverityTag / Drawer / EChart
    views/             8 个页面，路由表见 src/router.ts
    mock/              6 份样例数据（health/state/series/metrics/events/batch）
    utils/             格式化、车位映射、事件归并
    styles/            tokens.css（设计令牌）+ base.css（reset 与通用件）
```

## 页面与数据

| 路由 | 页面 | 数据来源 |
| --- | --- | --- |
| `/` | 总览大屏 | `/state` 轮询 + `/series` + `/metrics` + `/events` |
| `/station` | 站级拓扑（20 车位 2D 网格） | `/state` |
| `/allocation` | 功率分配（车辆 × 实际功率） | `/state` |
| `/experiment` | 实验与对比 | `/batch/latest` + `public/data/b_28d_summary.json` |
| `/runs` | 运行记录 | `/state` + `/metrics` + `/series` |
| `/events` | 异常与事件流 | `/events` |
| `/settings` | 运行配置 | `/health` + `/state` + 控制类 POST |
| `/data` | 数据与导出 | `/health` + ZIP 导出 |

## 三个必须知道的口径

1. **页面只读**：刷新、切页、停留都不会启动或停止仿真。所有控制动作只在「运行配置」页或总览的
   快捷操作里由按钮触发，按钮旁写明后果；结束运行会重置仿真时钟。
2. **`execution.command_id === null` 时不要相信 0 kW**：这时决策点正在换计划，`site_power_kw`
   会瞬时为 0。前端沿用上一次非空读数，并在状态条标注「计划切换中」。
3. **功率与状态来源不同**：功率取 `execution.vehicles[].actual_power_kw`（设备执行回执），
   状态取 `snapshot.vehicles[].state`（决策快照），两者可能相差一个控制周期。因此界面上
   「有功率即充电中」优先于快照状态，避免出现「6.8 kW 但显示等待充电」的自相矛盾格子。

## 已处理的已知坑

| 坑 | 处理 |
| --- | --- |
| `command_id === null` 功率瞬时为 0 | 沿用上一非空值 + 「计划切换中」提示，运行已结束时不再沿用 |
| `/series` 单次约 245~680 KB | 进页面拉一次，之后 30 秒或手动刷新；拉取中显示骨架 |
| 28 天日期被解析成年份 | 横轴 `type: 'category'`，标签是 `MM-DD` 字符串 |
| 曲线「梳齿」 | 按 `sim_time_utc` 去重，保留 `execution_seq` 最大的一条 |
| 同期会话数 > 20 个车位 | 前 20 个会话映射 P01–P20，多出的不伪造车位，页面明确提示 |
| 事件文案含非 UTF-8 残留 | 原样展示后端字符串，不做二次转码 |
| 每个控制周期一条 ACCEPTED 回执 | 不逐条列；只列裁剪/拒绝/超时，避免淹没异常 |

## Mock 模式

`npm run dev:mock`。`src/mock/` 下 6 份数据：`health / state / series / metrics / events / batch`。
`state.json` 的仿真时钟会随真实时间轻微递增，模拟在跑；控制类 POST 在 mock 下只回执成功。
mock 数据取自真实样本（`state` 取某次回放中段 12 辆车、60 kW 的时刻），页面右上角始终显示 `MOCK`。

## 自测记录

- `npm run dev` + 后端在跑：8 个页面均可打开，无控制台报错
- `npm run build`：通过（`dist/` 产出）
- 后端关闭：顶部横幅 + 「快照（非实时）」，页面不白屏、不无限转圈
- 表盘在 0 / 7 / 60 kW 三种读数下均可读（0 kW 时保留起始弧与端点刻度）
- 站级 20 格可点，详情随选中切换；筛选「只看在充」不改变车位号
- 实验页柱图 3 档 × 3 策略、28 天折线横轴为日期、三策略颜色固定
- 1440 / 1920 两档无横向滚动条；`Tab` 可遍历所有按钮，焦点有 2px 描边

## 已知取舍

- 「车位号」是前端按接入顺序的稳定映射，后端只给 station_id；页面已注明，不作为设备地址使用。
- 「历史运行」列表后端暂无接口，页面如实留白，不伪造记录。
- 策略切换没有后端接口，配置页只展示当前策略与可用性，不做「选了没生效」的假开关。
- 3D 视图本期不做：`StationGrid` 预留 `scene` 入参，将来只替换渲染层，信息与交互不变。
