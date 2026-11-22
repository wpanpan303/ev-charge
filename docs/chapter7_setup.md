# 第7章：统一配置与三人交接

本章把配置入口和程序启动方式统一。真实样本审计、字段清洗、公开快照隔离已有实现；第9章另已完成A设备引擎和离线回放。B的正式策略/网关、C的云端API/看板及完整实验业务仍待接入。配置检查通过只代表配置一致，完整闭环须另行验收。

## 1. 两份配置各管什么

| 文件 | 修改范围 |
| --- | --- |
| `config/base.yaml` | 模型与运行参数、消息配置、各输出路径；通过 `data_config: config/data.yaml` 指向第二份配置 |
| `config/data.yaml` | `acn`数据来源、查询窗口、下载参数，以及`cleaning`清洗规则 |
| `.env` | 本机允许覆盖的`EV_...`变量；可用键见`.env.example`，不要提交令牌 |
| `config/mosquitto.conf` | 本机Broker配置示例模板，运行时不直接使用 |

单车上限7 kW、站点容量60 kW、效率1是本项目的**仿真假设**，不是Caltech实测设备参数。本次拆分保留原模型、容量、策略和种子值。不要把查询日期当成仿真强制终止时间；查询结束后仍连接的会话须继续处理到实际拔枪。

三人共享同一调用方式：

```python
from src.common.config import load_config

config = load_config()
events_file = config["paths"]["processed_events"]
capacity_kw = config["capacity_kw"]
```

`load_config()`合并两份YAML，仍返回原来的平面接口，例如`config["acn"]`、`config["cleaning"]`和`config["paths"]`，不用在业务中各读一次YAML。优先级为：**非空进程EV变量 > 根目录`.env`中的非空EV变量 > YAML**。空值不覆盖默认值；只处理明确支持的覆盖键。读取不会修改`os.environ`，返回值和检查输出不包含令牌。

所有相对路径，包括`data_config`，均相对项目根目录解析，不相对终端当前位置或另一份YAML所在目录。`paths`返回绝对`Path`。新增统一路径包括`historical_sessions`、`audit_summary`、`audit_report`及`mosquitto_dir`；不要在新模块中重新拼一套默认文件名。历史数据文件供离线审计，不能直接交给在线调度器。

## 2. 先检查，再接入业务

打开PowerShell并进入本机项目根目录。以下路径只是示例，B、C可以放在其他盘或目录：

```powershell
Set-Location -LiteralPath 'D:\传感网与物联网技术\ev-charge'
.\.venv\Scripts\python.exe -m src.common.config --check
```

如果是新电脑，先按第6章准备Python 3.13 64位和本地Mosquitto；再重建自己的虚拟环境。已完成第6章的电脑不用重复建环境：

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
```

从项目根目录，逐个验证各入口使用的是同一套有效配置：

```powershell
.\.venv\Scripts\python.exe -m src.data.download --check-config
.\.venv\Scripts\python.exe -m src.data.normalize --check-config
.\.venv\Scripts\python.exe -m src.edge.main --check-config
.\.venv\Scripts\python.exe -m src.cloud.main --check-config
.\.venv\Scripts\python.exe -m src.experiments.run --check-config
.\.venv\Scripts\python.exe -m ui.app --check-config
```

这些命令用于配置检查。未实现的业务入口在正常启动时仍明确退出，不会假装已启动服务。选择另一份完整模型配置时，给入口传`--config 路径`；该文件的`data_config`决定配套的数据配置。

当前为`data_mode: real`。真实数据缺失时检查并补齐路径，不自动切换人工数据或生成替代样本。

## 3. 标准化如何使用配置

普通运行直接使用统一配置中的原始文件、清洗规则和各输出路径：

```powershell
.\.venv\Scripts\python.exe -m src.data.normalize --audit
```

如确需临时指定输入或输出，显式命令行参数优先于合并后的统一配置。未显式指定的输出使用各自配置路径，不能假设所有文件必须在一个目录。若使用`--out`临时导出，请同时指定独立的`--manifest`；正式验收使用与配置路径一致的产物。manifest中的项目内路径按项目相对路径保存，项目外路径保留绝对形式。

只有需要把取数窗口与原始JSON的`_meta`对齐时，才使用：

```powershell
.\.venv\Scripts\python.exe -m src.data.normalize --audit --sync-config
```

`--sync-config`只更新所选`data.yaml`中的`acn`起止时间，不修改7 kW、60 kW等模型参数。更新标准化源码或重新取数后，应重新生成配套manifest和产物，避免混用旧审计结果。

## 4. Broker跟随有效端口启动

先查看渲染结果，不写运行文件、不启动服务：

```powershell
.\.venv\Scripts\python.exe -m src.common.broker --check
```

确认后启动，并保持当前终端开启：

```powershell
.\.venv\Scripts\python.exe -m src.common.broker --start
```

也可以使用PowerShell包装入口：

```powershell
.\scripts\start_broker.ps1 -CheckOnly
.\scripts\start_broker.ps1
.\scripts\start_broker.ps1 -Config config/base.yaml
```

启动器通过`load_config()`取得有效host和port，生成`runs/broker/mosquitto-runtime.conf`，再调用`paths.mosquitto_dir`下的本地程序。修改本机`EV_MQTT_PORT`后无需手改静态模板。基础版只监听`127.0.0.1`；端口占用会明确报错，不停止其他程序。按Ctrl+C只停止本次创建的Broker子进程，不注册系统自动服务。

## 5. 一次完成本章验收

```powershell
.\.venv\Scripts\python.exe -m src.common.check_project --check
```

该入口检查目录、拆分配置、各程序的只检查模式和全部单元测试，输出：

- `runs/chapter7/chapter7_check.json`
- `runs/chapter7/chapter7_check.md`

默认不启动真实MQTT服务。需要额外验证本机hello收发时，先停止自己日常开发的Broker，再执行：

```powershell
.\.venv\Scripts\python.exe -m src.common.check_project --check --broker-smoke-test
```

该可选测试短暂启动本次Broker，测试后自动停止自己的子进程。端口被其他程序占用时不抢占。报告应检查最终通过/失败状态；不能用上一次报告替代本次执行。

## 6. 三人同步清单

- 同步`src/`、`scripts/`、`tests/`、`ui/`、`docs/`、`config/base.yaml`、`config/data.yaml`、静态Broker模板、`.env.example`、依赖清单及锁定文件。
- **不复制`.venv`，不共享`.env`或令牌。** 每人在本机Python 3.13 64位下按锁定文件重建环境。本地覆盖仅放自己的`.env`。
- `tools/mosquitto`按第6章分别准备同版本本地程序和配套DLL，不只拷贝一个exe。不同Windows路径无需改源码。
- 若共享当前公开样本，应连同来源说明、manifest及对应处理产物保持同一版本；不要用一个同名文件替换后继续沿用旧哈希。
- 每人拉取修改后先运行本章验收。A负责数据与清洗项，B负责模型和调度参数，C负责消息与服务配置；共享字段变更先同步另外两人，避免三份配置逐渐分叉。
