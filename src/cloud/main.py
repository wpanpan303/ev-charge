"""C：待实现 FastAPI 应用、MQTT 接入和调度任务。

尚未创建 app，避免误以为云端服务已经可用。
实现后只用一个 worker，后台调度不使用 --reload 重复启动。
"""

if __name__ == "__main__":
    from src.common.entrypoint import check_only_main
    check_only_main("云端服务尚未实现；请由 C 按方案建立 API 和 MQTT 接入。")
