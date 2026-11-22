# 验收用例

已实现数据清洗 `test_normalize.py` 与信息隔离 `test_visibility.py`，使用标准库 unittest（时区数据来自tzdata）：

```powershell
python -m unittest discover -s tests -p 'test_*.py' -v
```

覆盖：因果负载、原始对象不变、缺申报占桩、时钟偏差、零目标、拔枪同刻更新拒绝、逾期申报、同刻排序、嵌套重叠、精确/冲突重复、时间解析、跨窗尾部、分页缺失、非法数字和确定性。
新增：乱序/同刻申报、夹取后稳定顺序、首正后零、取消后主队列不删样本、站点日期及夏令时、私有历史保存、完整公开对象白名单、未来事件变更不提前影响输入/示例命令、跨午夜保留电量、累计目标替换、序列化不可反向修改状态。

真实样本、哈希和全部测试一起验收：`python -m src.data.check_chapter5 --check`。
测试中的分配函数只是因果隔离探针，不是正式EDF/LP，不产生调度性能结论。

后续由各成员补齐：A 的设备积分与跨日，B 的受限策略与断云接管，C 的消息幂等与 API，以及三人共同的完整闭环验收。

第7章新增`test_config.py`、`test_broker.py`、`test_project_integration.py`，验证分离配置、环境优先级与不污染、非法配置、代理端口一致及清洗程序实际使用覆盖路径。统一验收：`python -m src.common.check_project --check`。

A的第9章新增`test_device.py`、`test_control.py`、`test_engine.py`、`test_model_runner.py`，覆盖功率积分、完成/拔枪截断、需求修改、容量事件、计划失效、缓存序号、失败回滚、未来信息隔离、真实数据哈希及增量包边界。
完整模型验收：`python -m src.edge.check_model --check`。该入口另运行人工手算和真实事件的测试功率回放，不代表B/C完整闭环或正式算法性能验证。

`test_cloud.py` 验证快照调度去重、执行报告乱序、白名单和批量可重复性。将 `EV_TEST_MQTT` 设为 `1` 后，同一套命令还会用本机 Mosquitto 的独立端口跑 MQTT、FastAPI、Streamlit 和导出链路。Mosquitto 可由 PATH 或 `MOSQUITTO_EXE` 指定。
