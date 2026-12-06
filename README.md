# 园区充电桩有序充电与削峰调度系统

A设备模型、B正式算法/网关/指标、C云端/数据库/网页的完整整合版。团队统一从 **main** 获取可运行版本；dev-a/dev-b/dev-c保留个人开发工作。

## 已有环境，第一次运行

三位成员继续使用各自已配置好的 **Python 3.13 64位环境和Mosquitto**，不用复制A的虚拟环境，不用重新安装软件。

```powershell
git clone https://github.com/wpanpan303/ev-charge.git
cd ev-charge
```

1. 使用已有项目`.venv`，或在IDE/终端选择已装好项目依赖的Python环境。
2. 双击`setup_project.cmd`。它只检查已有环境，识别已有Mosquitto，准备本机真实数据；不安装软件。
3. 按提示隐藏输入私下获得的ACN API令牌；也可以先复制`.env.example`为`.env`并填写`ACN_TOKEN`。令牌只保存在本机，不提交Git。
4. 双击`start_demo.cmd`，选择 **1：真实历史会话**。就绪后网页自动打开，在网页点击“开始运行”。

若在另一个目录新克隆，且所选环境不在本项目`.venv`，可以直接用已有环境的解释器运行：

```powershell
# 把python换成你已配置好环境的解释器，下面不创建/安装环境。
python scripts/setup_project.py
python start_demo.py --real --open-browser
```

网页默认`http://127.0.0.1:8501`，API默认`http://127.0.0.1:8000`。保持启动终端打开；按Ctrl+C停止本次启动的服务。

## 已有仓库，更新到完整版

有未提交代码时，先保存到自己的开发分支，再更新运行版：

```powershell
git fetch origin
git switch main
git pull --ff-only origin main
.\setup_project.cmd
.\start_demo.cmd
```

`.env`、`.venv`、本机数据、数据库和运行结果均被Git忽略，更新源码会保留它们。更新后准备程序会按本机源码版本重新核对/清洗数据。
需要继续个人开发时，在个人分支执行`git merge origin/main`，再继续修改和提交；不要强行覆盖自己尚未保存的工作。

## Mosquitto已有，但程序没找到

程序优先使用`config/base.yaml`里的目录；也会查找PATH、`MOSQUITTO_DIR`及常见安装目录。
如果安装在其他位置，在本机`.env`中增加目录（不是exe文件名）：

```dotenv
EV_MOSQUITTO_DIR=E:/Mosquitto
```

三个人的路径可以不同，端口和业务参数仍通过同一个`load_config()`读取。默认仅监听127.0.0.1:1884。出现端口占用时，先正常结束之前的演示进程再启动。

## 真实数据如何到每台电脑

数据来自[Caltech ACN-Data官方API](https://ev.caltech.edu/dataset.html)，不是实时实体充电桩连接。
源码不包含用户令牌、原始JSON或A电脑上的清洗结果。每台电脑第一次运行真实模式时会：

1. 从本机`.env`读取`ACN_TOKEN`；没有时交互提示隐藏输入。
2. 自动下载完整分页，核对总数，保存原始页面、SHA256及来源凭证。
3. 在本机清洗，生成审计、私有事件和manifest；后续启动复用一致的数据。

当前`config/data.yaml`查询Caltech 2019-05-01至2019-05-02的UTC开发窗口，已有验证结果为36会话、33个正需求候选、106条事件，实际以API返回和审计为准。
API认证/网络失败会明确停止真实模式，不会把人工数据当真实数据运行。
没有令牌时可选 **2：人工三车验收**，它明确标为fixture，与真实结果分开。

手动查看/准备数据：

```powershell
python -m src.data.download --dry-run
python -m src.data.prepare --prompt-token
```

修改数据查询窗口后，请为`paths.raw_data`选择新的文件名，再重新准备数据，保留旧原始文件。
运行期间不要更换当前数据来源。

使用数据时请引用：Lee, Z. J., Li, T., & Low, S. H. (2019). *ACN-Data: Analysis and Applications of an Open EV Charging Dataset*. ACM e-Energy 2019。

## 网页功能

Streamlit 版（`ui/`）是九页结构，左侧按“运行态 / 分析态 / 操作态”分三组：

**运行态**

- **总览大屏**：状态条（MQTT / 云端 API / 边缘 + `CLOUD`/`FALLBACK`/`RESYNC`）、站级负荷表盘（绿 0–80% / 橙 80–95% / 红 95–100%）、双轴功率曲线（含容量线与在充车辆数）、四张 KPI、本次运行判读（峰值负荷、峰值同时在充、贴容量时长、零功率时长）、“运行画像”6 张图（累计交付、单周期交付、状态环、缺电 Top5、负荷分档时长、事件密度）、最近事件与运行摘要。
- **站级拓扑**：20 车位等距 3D 场景，可拖动旋转、俯视、缩放、复位；与 2D 车位网格共用同一份“车位 → 车辆”映射，切换不改变选中；点击车位在右侧查看状态、实际功率、目标与已交付、完成进度、申报离站。
- **功率分配**：站点实际功率 / 容量 / 在充车数，车辆×分配表，可只看正在供电的车；总功率为 0 但仍有车等待时给出“两阶段 LP 主动推迟充电”的解释。

**分析态**

- **运行记录**：本次运行详情与指标、功率曲线、一键导出运行包。
- **实验与对比**：策略 × 容量档柱图与自动结论句、明细表、28 天逐日折线（可点选当日明细）。
- **异常与事件流**：计划被裁剪 / 被拒绝 / 回执超时 / 进入 `FALLBACK` 的时间线；正常 `ACCEPTED` 回执不逐条列出（每次控制周期都有一条，会淹没异常），计数在页面顶部。

**操作态**

- **运行配置**：开始 / 暂停 / 继续 / 结束、容量调整、断云注入；策略在启动时确定，换策略需重启，页面如实说明。
- **场景编辑（自由仿真）**：本机会话沙箱，从空站添加车辆、逐分钟推进；均分与 EDF 前端即时求解，滚动 LP 调后端 `POST /scenario/plan`。
- **数据与导出**：数据来源（模式、源会话数、页数、SHA256 前 12 位）、运行包导出、SQLite 五张表的只读视图。

补充说明：

- 开始、暂停/继续、结束；暂停和结束会停止当前供电。
- 模拟断云：B 受限 EDF 接管；恢复后按新快照重新调度并补传日志。
- 均分、EDF、滚动 LP 三种正式策略；在线默认滚动 LP，CLARABEL 求解。容量宽松时三者趋同，紧容量时 LP 缺电更少。
- 正式 B 网关的限额、命令版本、幂等回执和设备防御检查。
- 离站最终电量结算、SQLite 保存、运行包导出和批量策略对比。

唯一仿真时钟和电量由 A 引擎维护；算法只能看到已释放公开状态，不能读取未来实际拔枪、未来申报或历史最终电量。7 kW 单车上限、60 kW 常规容量和效率 1 属于模型设置。

已有环境可直接启动人工三车体验（3D 场景已改为纯几何，不再需要物理引擎）：

```powershell
python -m pip install -r requirements-lock.txt
python start_demo.py --fixture --open-browser
```

## 两套界面怎么选（重要）

仓库里同时有两套界面，**读的是同一个后端 API（127.0.0.1:8000），数据一致，只是外观和入口不同**：

| 界面 | 启动方式 | 地址 | 说明 |
| --- | --- | --- | --- |
| **Vue 正式版**（浅色） | 双击根目录 start_web.cmd（或 cd web && npm run dev） | http://localhost:5173 | 汇报演示用这套；需要 Node 18+，且后端已在运行 |
| Streamlit 版（深色九页） | 双击 start_demo.cmd | http://localhost:8501 | 自带后端/MQTT，一条命令起全套；适合现场调数据、看日志 |

常见误解：
- 跑 start_demo.cmd 打开的是**深色 Streamlit 版**，不是旧版本，也不是 Vue 版。要看 Vue 版请用 start_web.cmd；
- Vue 版需要后端在跑：先 start_demo.cmd（或单独启动 API），再 start_web.cmd；
- 5173 被其它项目占用时，用 
pm run dev -- --port 5180，打开 http://localhost:5180。

### 前端（Vue）正式版界面

仓库里的 `web/` 是另一套 Vue 3 + Vite 的正式版界面（同样九页，含 3D 车位场景、运行画像、场景编辑），需要 Node 18 以上：

```powershell
cd web
npm install
npm run dev          # http://localhost:5173，/api 代理到 127.0.0.1:8000
npm run dev:mock     # 无后端时用 mock 数据，右上角显示 MOCK
npm run build        # 产出 dist/
```

- 页面只读，所有写操作都是显式按钮并注明后果；刷新不启动仿真、不写数据库。
- 3D 场景几何来自 `web/public/data/station_scene.json`，与 Streamlit 版是同一份模型。
- 场景编辑的滚动 LP 调用后端 `POST /scenario/plan`；接口不可用时按钮置灰并如实说明，不在前端实现线性规划。

## 生成策略比较

使用同一真实历史样本运行三种正式策略、三档容量和独立ASAP参考：

```powershell
python -m src.experiments.run --mode batch
```

结果在`runs/batch_*_summary.json`及各run目录。网页“批量策略对比”会读取本机同数据模式的结果；新电脑尚未生成时会提示暂无结果。
当前窗口是开发样本，比较结果不代表独立测试集上的泛化结论；ASAP参考明确关闭站级限额，须与缺电量/满足率一起解读。

## 用模拟数据演示高峰和断云

使用已有的 Python 和 Mosquitto，双击 `start_demo.cmd`，选 **3 早高峰集中到达**或 **4 普通工作日**。看板就绪后点击“开始运行”。模拟模式可离线使用，无需 ACN 令牌。

- 早高峰每天有 20 个会话。15 辆车在北京时间 08:30 至 08:40 到达，其中 5 辆停留时间较短，另有 2 辆提前离站。
- 普通工作日每天有 20 个会话，分为上午到达的通勤车辆和午间至下午到达的短停车辆。
- 两个场景都有 20 个模拟充电位，每个会话由接入、申报和拔枪三个事件组成。用户申报在接入时可见，实际拔枪在发生时生效。

先看站点实际功率与容量线，再把容量从 60 kW 调到 30 kW，或注入 600 仿真秒断云。恢复后可检查网关回执和运行模式变化，待车辆离站后查看结算指标并导出运行包。需要放慢答辩演示时，在项目目录运行：

```powershell
.\start_demo.cmd --synthetic morning-peak --step-wall 1 --open-browser
```

对同一批车辆比较均分、EDF、滚动 LP，可在另一个终端用项目所用的 Python 环境运行：

```powershell
python -m src.experiments.run --synthetic morning-peak --capacities 0.6
```

`0.6` 表示无约束 ASAP 峰值的 60%。看板按事件哈希显示当前场景匹配的批量结果。支持在启动和批量命令上添加相同的 `--seed 42 --days 7`，分别控制随机种子和天数。天数支持 1 到 28，现场建议使用默认 1 天。

只生成文件时运行 `python -m src.data.synthetic --synthetic workday --output runs/synthetic_workday`。生成器版本、随机种子、场景、会话数和事件 SHA256 都写入 `manifest.json`。在线演示的生成文件位于本次 `runs/demo_start/` 子目录，批量输入位于 `runs/synthetic_inputs/`。在线模拟数据库位于 `runs/c-synthetic.sqlite3`。

期末报告可把 ACN 历史会话用于真实数据回放，把生成场景用于可复现的压力测试。写明模拟参数，并把策略结论限定在相同车辆和相同容量条件下。

## 参数和分工

| 文件/目录 | 内容 |
| --- | --- |
| config/base.yaml | 模型、端口、运行策略和路径 |
| config/data.yaml | 官方查询窗口与清洗参数 |
| src/data、src/edge/engine.py、device.py | A的数据和唯一设备引擎 |
| src/algorithms、src/edge/gateway.py | B正式策略与网关 |
| src/cloud、ui/app.py | C云端、数据库、API和网页 |
| src/edge/b_adapter.py、real_peer.py | 三方真实运行接线 |
| src/experiments | 正式指标、批量实验和导出 |
| docs | 各阶段接口和交付细节，以当前源码和本README为运行依据 |

## 环境出错时

复用已有环境并核对`requirements-lock.txt`。若提示缺依赖，在该环境执行`python -m pip install -r requirements-lock.txt`。
若Windows明确提示“应用程序控制策略已阻止”NumPy或求解器DLL，需要在对应电脑处理被拦截组件；源码更新不能解除该电脑的系统策略。
首次准备不下载或注册Windows服务，不修改全局Python或安全设置。
