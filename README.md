# 园区充电桩有序充电与削峰调度系统

当前工作区已整合A设备模型、B正式算法/网关/指标、C云端/数据库/网页。真实会话由Caltech ACN官方API自动获取，保留分页原文和来源凭证；数据属于历史记录，设备执行使用同一仿真引擎。

## 运行完整项目

Windows双击根目录的`start_demo.cmd`，选择 **1：真实历史会话**。程序会一起启动消息代理、云端、唯一设备执行器和网页；在页面点击“开始运行”。保持启动窗口打开，按Ctrl+C结束自己的后台服务。

也可在项目根目录运行：

```powershell
.\.venv\Scripts\python.exe start_demo.py --real --open-browser
```

网页：`http://127.0.0.1:8501`；API：`http://127.0.0.1:8000`。端口均读取统一配置。
页面支持开始、暂停/继续、结束、调容、模拟断云、恢复同步、车辆与实际功率/电量展示和运行包导出。
正式运行默认滚动LP；云计划经B网关校验/裁剪/幂等处理后才交给A执行。断云由B的受限EDF接管，恢复后只接受新快照计划。完整事件和未来拔枪仍留在执行器私有侧。

## 生成正式策略比较

```powershell
.\.venv\Scripts\python.exe -m src.experiments.run --mode batch
```

三种正式策略（均分、EDF、滚动LP）使用同一真实队列、同一设备模型和同一指标函数，在ASAP峰值的1.0/0.8/0.6容量下运行；ASAP是单独无站级容量限制的参考。结果写入`runs/batch_*_summary.json`，网页批量对比区会读取当前模式的结果。样本为当前历史开发窗口，不能当独立测试集泛化结论。

## 官方自动取数

令牌仅放本机`.env`的`ACN_TOKEN`，不在代码、截图和Git中分享。当前活动原始文件由`config/base.yaml`的`paths.raw_data`指定。

```powershell
.\.venv\Scripts\python.exe -m src.data.download --dry-run
.\.venv\Scripts\python.exe -m src.data.download --output data/raw/acn_next.json
```

已有输出拒绝覆盖。成功时会同时生成`.source.json`来源凭证和`.pages`原始分页目录，核对记录总数及每页SHA256。换用新文件后须更新统一原始路径并运行`python -m src.data.normalize --audit`，随后重启服务；不要在正在运行的实验中切换来源。

## GitHub三人协作与新成员开始

仓库采用私有协作，`main`保存已经共同验收的版本；A、B、C分别使用`dev-a`、`dev-b`、`dev-c`。
B、C先接受仓库邀请，再在准备存放项目的目录运行：

```powershell
git clone https://github.com/wpanpan303/ev-charge.git ev-charge
cd ev-charge
git switch dev-b
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.\.venv\Scripts\python.exe -m src.common.config --check
.\.venv\Scripts\python.exe -m src.edge.main --fixture-demo
.\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_*.py'
```

A将`dev-b`改为`dev-a`，C改为`dev-c`。Python统一3.13 64位；每人建立自己的`.venv`和`.env`。
首次提交若Git提示身份未配置，在本仓库设置自己的`user.name`和`user.email`。

每次工作先在个人分支执行`git pull --ff-only`。修改完成后检查`git status`，提交属于自己任务的文件，再`git push`。
在GitHub发起从个人分支到`main`的Pull Request，由另一名组员核对改动和测试结果后合并。
需要同步main的新改动时，在个人分支执行`git fetch origin`及`git merge origin/main`，处理冲突后再推送。

源码、两份配置、锁定依赖、测试和人工样例随仓库共享。`.env`、`.venv`、真实raw/processed数据、运行记录、数据库及Mosquitto二进制由各电脑独立保管，已配置忽略规则。
新成员可先跑人工样例和单测；真实回放及第5/9章完整验收须向A取得同一版本原始JSON与来源说明，并在本机重新运行`python -m src.data.normalize --audit`。
broker启动和第6章完整自检还需要按`tools/README.md`准备本机Mosquitto。不要把缺失真实数据或本机程序误当作算法错误。

## A明日汇报与自动取数

已有真实样本时，可重新清洗、运行完整设备验收、验证本机MQTT遥测链路，并生成可双击打开的离线报告：

```powershell
.\.venv\Scripts\python.exe scripts/prepare_A_demo.py
```

Windows也可双击根目录的`prepare_A_demo.cmd`，检查通过后自动打开报告。

报告为`runs/A_report/A_progress.html`，属于历史回放证据页面。没有本机Mosquitto时可用`--skip-mqtt`，报告会明确显示跳过，不能称网络链路已通过。
已有broker会保留；脚本若自行启动临时broker，会在检查完成后停止自己的进程。脚本不联网取数、不替换原始JSON、不改变统一参数。

官方自动下载使用`config/data.yaml`的站点、UTC起止时间和最低电量。先查看计划，再另存下载：

```powershell
.\.venv\Scripts\python.exe -m src.data.download --dry-run
.\.venv\Scripts\python.exe -m src.data.download --output data/raw/acn_caltech_api.json
```

第二条需要先在[ACN官方数据页](https://ev.caltech.edu/dataset.html)注册并取得API令牌，只填本机`.env`的`ACN_TOKEN`，不在命令参数、截图或Git中共享。
已有输出会拒绝覆盖；下载成功后同目录还有`.source.json`来源凭证与`.pages`原始分页目录。官方API获取的是历史会话，不能声称实时连接了园区实体充电桩。

下载与清洗分开。要验证另存的新数据，可明确选择独立输出，不覆盖现有演示样本和清洗结果：

```powershell
.\.venv\Scripts\python.exe -m src.data.normalize --input data/raw/acn_caltech_api.json --out data/processed/api_probe --manifest data/processed/api_probe/manifest.json --audit
```

查看新样本审计后，再由A决定是否将它切换为团队统一数据。现有36会话只是开发样本，正式多日队列、数据集划分和正式策略对照仍需后续冻结。

## 负责人和目录

| 位置 | 用途 | 负责人 |
| --- | --- | --- |
| `config/base.yaml` | 三人统一默认值 | 三人评审 |
| `config/data.yaml` | 数据来源、查询窗口和清洗参数 | A牵头，三人评审 |
| `config/mosquitto.conf` | 本机 MQTT 代理 | C 配合部署 |
| `src/common/` | 配置与共享消息规范 | 三人共同 |
| `src/data/` | 下载、审计、标准化 | A |
| `src/edge/engine.py`、`device.py` | 唯一仿真时钟和设备执行 | A |
| `src/edge/gateway.py` | 限额、回执、断云接管 | B |
| `src/algorithms/` | 均分、EDF、滚动 LP | B |
| `src/cloud/` | 状态 API 和 SQLite 唯一写入端 | C |
| `src/experiments/run.py` | 批量实验编排 | C |
| `src/experiments/metrics.py` | 指标定义与计算 | B |
| `ui/` | C 页面骨架，A 车辆与功率组件，B 比较组件 | 三人共同 |
| `tests/` | 各自模块的验证和共同验收 | 三人共同 |
| `data/raw/` | 官方原始文件和来源清单 | A |
| `data/processed/` | 私有事件、审计和筛选结果 | A |
| `runs/` | 各次实验和边缘追加日志 | 三人共同 |

## 已统一的参数

- 真实数据模式：`real`；缺数据时不能自动改用人工数据。
- 站点：`caltech`；内部时间 UTC，显示时区 `America/Los_Angeles`。
- 常规控制周期：300 仿真秒；消息响应超时：2 墙钟秒。
- 单车上限：7 kW；站点容量：60 kW；效率：1；均为明确的模型配置。
- 主策略：`rolling_lp`；求解器：`CLARABEL`；随机种子：20261110。
- MQTT：`127.0.0.1:1884`；API：`127.0.0.1:8000`；看板：`127.0.0.1:8501`。
- 常规运行启用站级限额。无约束 ASAP 仅作为单独离线参考，业务实现时须显式处理。

## 配置读取规范

所有业务模块通过 `from src.common.config import load_config` 读取配置，
不自行复制默认值或读取另一份配置。

```python
from src.common.config import load_config

config = load_config()
raw_file = config["paths"]["raw_data"]  # 已解析为项目根目录下的绝对 Path
```

优先级：显式CLI参数（支持时）> 非空进程EV变量 > 根目录`.env`非空EV变量 > 两份YAML。
`base.yaml`保存模型/运行/路径，`data.yaml`保存`acn`查询与`cleaning`规则；业务仍只调用同一个`load_config()`。
每个入口独立读取配置，不依赖另一个PowerShell窗口。加载不会修改`os.environ`，不会将`ACN_TOKEN`放进配置对象或摘要。
`.env` 已建立且 `ACN_TOKEN` 为空。需要本机覆盖时参照 `.env.example` 取消相应行的注释。
令牌只由将来的下载器读取；配置检查不会输出令牌。
`--config` 可以选择另一份完整 YAML，但不会改变项目根目录的定义。
MQTT代理启动器同样读取`load_config()`，自动生成`runs/broker/mosquitto-runtime.conf`。
修改端口后不必同步编辑`config/mosquitto.conf`；该文件仅保留为单机模板。基础版地址仍固定为127.0.0.1。

## 环境安装与配置检查

本机已完成第6章环境安装和自检；以下安装命令供其他成员重建环境时使用。三人统一 Python 3.13 64 位。
若电脑上的 `py -3.13` 不可用，可确认 `python --version` 为 3.13 后直接使用 `python`。
在本项目根目录执行：

```powershell
python --version
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m src.common.config --check
```

配置检查默认只检查参数及路径定义；原始文件不存在会明确显示“待下载”。
下载原始数据后再运行严格检查：

```powershell
.\.venv\Scripts\python.exe -m src.common.config --check --require-data
```

`src.edge.main`已提供下方第9章离线模型模式；完整MQTT业务链路和看板仍待B/C接入。
MQTT代理可以单独验证：

```powershell
.\.venv\Scripts\python.exe -m src.common.broker --start
```

## 版本锁定文件

方案中的 `requirements-lock.txt` 应在首机完成安装、`pip check` 和求解器自检后生成。
本机已通过验收并生成真实 `requirements-lock.txt`；`requirements.txt` 保留为初始依赖说明。
自检通过后执行：

```powershell
.\.venv\Scripts\python.exe -m pip freeze | Out-File -FilePath requirements-lock.txt -Encoding utf8
```

## 数据审计与标准化 已实现

清洗算法使用标准库与IANA时区数据库；CLI通过统一入口读取YAML和.env。请使用已安装项目依赖的.venv。在项目根目录执行：

```powershell
python -m src.data.normalize --input data/raw/acn_caltech_raw.json --out data/processed --audit --sync-config
python -m unittest discover -s tests -p test_normalize.py -v
```

默认输入、各输出路径与清洗容差均从统一配置读取；显式CLI参数覆盖对应字段。
`--sync-config`只把`config/data.yaml`的ACN查询起止时间对齐到原始`_meta`，不修改`base.yaml`模型功率、容量或算法。
若用`--out`临时导出到其他目录，需同时显式指定`--manifest`；正式验收使用与YAML路径一致的产物。
所有相对路径以项目根目录解析；下载器的令牌不参与审计。

| 产物 | 用途 |
| --- | --- |
| `data/raw/manifest.json` | 原始 SHA256、大小、元数据、来源记录、程序版本和输出文件哈希 |
| `data/processed/audit.csv` | 每条原始记录一行的资格、质量标记、排除原因与更新审计 |
| `data/processed/events.jsonl` | 执行器私有的完整按时事件队列 |
| `data/processed/history.jsonl` | 仅离线使用的实际拔枪、历史交付量、历史完成与控制轨迹 |
| `data/processed/selection.json` | 开发候选会话及未进入候选的原因，不是训练/测试划分 |
| `data/processed/audit_summary.json` | 机器可读的审计计数 |
| `data/processed/audit_report.md` | 新手阅读的结果和使用说明 |

规则：每个结构有效会话保留 PLUGIN/UNPLUG；每次有效申报产生 USER_UPDATE。
无申报不补造需求。最多早于插枪 5 秒的申报夹至插枪时生效，保留原始提交时间和标记；
偏差更大时拒绝该条输入并记录原因。首次正目标之前的0只记审计，正目标之后的0是有效撤销。重复申报保留。
同刻顺序固定为 UNPLUG → PLUGIN → USER_UPDATE；夹至插枪的更新仍按原modifiedAt与原索引排序。时间保留秒级，不提前取整为 5 分钟。

完全相同的重复会话保留第一条；冲突 ID 和同桩重叠全部标记待复核；
每条原始记录均保留审计行，不根据将来的算法成绩筛选。
不同策略不得照播历史电流或把历史 kWhDelivered 作为在线需求。

重新运行会重建生成文件；原始 JSON 和来源说明不变。
manifest 的输出哈希用于核查产物是否一致，重新运行同一输入和策略规则可得到相同产物。
只读取 status 为 complete 且哈希一致的结果；中途写入失败会保留 in_progress 状态，须重新运行。

## A 现在的下一步

第5章已实现并有一键验收：

```powershell
.\.venv\Scripts\python.exe -m src.data.normalize --audit
.\.venv\Scripts\python.exe -m src.data.check_chapter5 --check
```

结果见 `runs/chapter5/chapter5_check.md`；接入用法和字段规则见 `docs/chapter5_handoff.md`。
`PrivateEventStream`只在A的执行器中创建。B的策略仅接`PublicSnapshot`，C只发布`to_dict()`白名单。
候选清单按“曾有效正目标”建立，后续取消仍保留；不得用事后候选资格过滤在线占桩事件。
当地日期使用每条记录的IANA站点时区；时区缺失或非法则明确排除并审计。

先阅读交接说明，再向 B 和 C 说明事件 schema 和候选规则。
`src/edge/engine.py`与`src/edge/device.py`已实现唯一仿真时钟、事件释放、功率积分和完成截断，具体见下方第9章。
当前 33 个正需求候选只是一天窗口的开发样本，正式评估前还需扩展数据范围并冻结时间划分。

## 第6章本机验收与日常使用

本机已经完成独立虚拟环境、依赖一致性、小LP、MQTT hello收发与数据回归测试。
实际版本、求解结果和依赖锁定哈希见 `runs/environment/environment-check.md` 与同名 JSON。

重新自检：

```powershell
.\.venv\Scripts\python.exe scripts/check_environment.py
```

自检会自行启动并停止它的MQTT进程。自检前先在其他代理终端按Ctrl+C停止已有代理；自检不会停止占用端口的其他进程。正式开发时单独启动代理并保留终端：

```powershell
.\scripts\start_broker.ps1
```

如果PowerShell阻止运行脚本，可直接运行程序，无需修改系统执行策略：

```powershell
.\.venv\Scripts\python.exe -m src.common.broker --start
```

Mosquitto 2.1.2从官方安装器解包到项目 `tools/mosquitto`，未执行系统安装器或注册服务。
`.venv`只属于当前电脑，不能直接复制给B/C；其他成员用相同Python版本重建环境，再执行：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
```

此验收仅代表当前电脑。完整云端、MQTT网关和看板业务仍按实施计划开发。

## 第7章目录和统一配置 已实现

目录及模块已按方案建立，`src`各包均有`__init__.py`。两份配置必须一起同步。
详细用法、三人同步清单见`docs/chapter7_setup.md`。

```powershell
.\.venv\Scripts\python.exe -m src.common.check_project --check
.\.venv\Scripts\python.exe -m src.common.broker --check
```

第一条核对目录、配置、六个入口的读取一致性和全部测试，输出`runs/chapter7/chapter7_check.md`。
需要额外验证真实MQTT hello收发时，先停止自己正在使用的代理，再运行：

```powershell
.\.venv\Scripts\python.exe -m src.common.check_project --check --broker-smoke-test
```

自检只关闭自己启动的代理，不会停止其他进程。六个业务入口均支持`--check-config`；该选项不启动业务。
`download`、`cloud.main`、`experiments.run`和`ui.app`的业务仍未实现，普通启动会明确提示；`edge.main`已有下方第9章的A离线模型模式。

## A的第9章设备模型与回放 已实现

`edge.main`现已支持人工三车和真实事件的离线模型模式；默认不启动完整MQTT闭环。

```powershell
.\.venv\Scripts\python.exe -m src.edge.main --fixture-demo
.\.venv\Scripts\python.exe -m src.edge.main --replay-real
.\.venv\Scripts\python.exe -m src.edge.check_model --check
```

说明见`docs/chapter9_A_guide.md`，手算表见`chapter9_manual_expected.md`，B/C接口提案见`chapter9_interface_handoff.md`。
结果在`runs/chapter9/model_check.md`，增量对接包为`runs/chapter9/A_device_handoff.zip`。
人工样例独立使用6kW/6kW，base默认7kW/60kW保持不变。真实回放使用测试功率信号验证物理执行，不是B正式策略。
当前G1仍等待B/C接入：A提供设备、快照和实际执行报告；B负责正式算法/网关/ACK；C负责消息/存储/API。

## 完整项目启动

完成真实数据审计并同步B正式算法与网关后，运行`python start_demo.py --real --open-browser`，或双击`start_demo.cmd`选择真实模式。启动器统一启动本机代理、云端API、唯一设备执行器和网页；退出启动终端会清理自己的后台进程。详见`docs/c-integration.md`。
