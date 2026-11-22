# 本地运行工具

`mosquitto/` 保存从官方 Windows x64 2.1.2 安装器解包的程序和依赖DLL。
未执行系统安装器，不注册Windows服务，不更改系统MOSQUITTO_DIR。
启动时使用项目 `config/mosquitto.conf`，仅监听127.0.0.1:1884。

```powershell
.\scripts\start_broker.ps1
```

原始安装器和7-Zip引导工具保存在 `downloads/`、`7zip/`；来源和SHA256在
`runs/environment/downloads.json`中记录。不要直接运行其中的安装器或Uninstall.exe。

官方来源：
- https://mosquitto.org/download/
- https://www.7-zip.org/download.html

这些本机二进制不提交源码仓库。其他成员需要在自己的Windows电脑准备工具并完成自检。
