# 官方原始数据

负责人 A。首次下载文件统一命名为 `acn_caltech_raw.json`，与 base.yaml 一致。
从 https://ev.caltech.edu/dataset.html 获取；先尝试 Caltech 2019-05-01 至 2019-05-02 的普通会话。
日期范围是候选条件，是否有数据以实际返回为准。

保留原始 JSON 不改动。旁边建立 `manifest.json` 或先写 `source.txt`，记录：

- 官方 URL、站点、起止日期、最低电量和是否含时序；
- 实际下载时间、返回记录数、原始文件名；
- SHA256（可用 PowerShell `Get-FileHash` 计算）；
- 官方原始论文的引用。

检查 sessionID、stationID、connectionTime、disconnectTime、userInputs。
在 userInputs 中查看 kWhRequested、requestedDeparture、modifiedAt 是否有有效值。
这里只存真实原始文件；人工联调样例不得伪装成官方记录。

## 官方API自动获取

`src.data.download`读取统一配置，采用带令牌的官方HTTPS接口；会跟随全部分页，核对远端总数，保存每页原始响应与SHA256。
先用`python -m src.data.download --dry-run`查看查询计划。令牌只放本机`.env`的`ACN_TOKEN`。
建议首次使用`--output data/raw/acn_caltech_api.json`，保留已通过验收的原样本。程序拒绝覆盖已有JSON、来源凭证或分页目录。
查询范围为`start <= connectionTime < end`，不因查询结束而截断已连接车辆的真实拔枪事件。
默认不下载电流/pilot时序；这些历史完成值不能作为在线调度的提前信息。

输出包括聚合JSON、同名`.source.json`来源凭证，以及同名`.pages`目录中的原始页面。聚合JSON是接口记录的汇集，页面原始bytes单独留存。
下载失败不会提交半份样本；模拟HTTP测试通过不代表真实在线下载已通过，实际状态以带有效令牌运行的结果为准。
