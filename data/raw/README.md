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
