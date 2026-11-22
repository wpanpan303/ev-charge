"""B：边缘网关节点的 MQTT 接线（只在 `python -m src.edge.node` 启动时连网）。

本文件只做四件事：连 broker、订阅命令、把遥测喂给网关、把回执发回去。
**业务判断不在本文件**，全部在 `command_router.CommandRouter` 与
`gateway.EdgeGateway` 里，所以不起 broker 也能单测。

和上一版的差别（原来这里全是硬编码）：

- 容量、主题、地址、超时从统一配置 `config/base.yaml` 读，不再写死 10.0 kW /
  127.0.0.1 / 1884；
- 断网时的"本地快照"不再凭空造 A、B 两辆车和 09:30/11:00 离站时间，而是用网关从
  遥测积累的本地权威状态；没有遥测就明确跳过并记日志；
- 命令走 `receive_public_plan`（第13章白名单），旧格式 `{"plans": ...}` 仍兼容；
- 边缘事件写入 `runs/edge_logs/<run_id>.jsonl`（`EdgeEventRecorder`，断网期间照写）；
- 不再在 import 时连接并 `loop_forever()`，改成 `main()`，可被导入、可被测试。
"""
from __future__ import annotations

import json
import os
import signal
import sys
from pathlib import Path

import paho.mqtt.client as mqtt

from src.edge.command_router import CommandRouter
from src.edge.event_log import EdgeEventRecorder
from src.edge.gateway import EdgeGateway
from src.edge.offline_buffer import OfflineBuffer


def build_runtime(config: dict, *, run_id: str | None = None,
                  recorder: EdgeEventRecorder | None = None) -> tuple[CommandRouter, dict]:
    """按统一配置组装网关与路由；返回 (router, mqtt设置)。"""
    mqtt_config = config["mqtt"]
    topics = mqtt_config["topics"]

    recorder = recorder or EdgeEventRecorder(
        path=config["paths"]["edge_log_dir"] / f"{run_id or 'edge_boot'}.jsonl",
        run_id=run_id or "edge_boot",
    )
    gateway = EdgeGateway(
        capacity_kw=config["capacity_kw"],
        reply_timeout_wall_seconds=config["reply_timeout_wall_seconds"],
        event_recorder=recorder,
        run_id=run_id,
    )
    router = CommandRouter(gateway, recorder=recorder)
    settings = {
        "host": mqtt_config["host"],
        "port": int(mqtt_config["port"]),
        "keepalive": int(mqtt_config["keepalive_seconds"]),
        "command_qos": int(mqtt_config["command_qos"]),
        "telemetry_qos": int(mqtt_config["telemetry_qos"]),
        "command_topic": topics["command"],
        "telemetry_topic": topics["telemetry"],
        "ack_topic": topics["ack"],
        "heartbeat_topic": topics["heartbeat"],
    }
    return router, settings


def main(argv: list[str] | None = None) -> None:
    import argparse

    parser = argparse.ArgumentParser(
        prog="python -m src.edge.edge_node",
        description="边缘网关MQTT节点：命令校验、回执、断云本地接管")
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--run-id", default=None)
    args = parser.parse_args(argv)

    from src.common.config import load_config

    config = load_config(args.config)
    run_id = args.run_id or os.environ.get("EV_RUN_ID") or "edge_boot"
    router, settings = build_runtime(config, run_id=run_id)
    gateway = router.gateway
    recorder = router.recorder
    offline = OfflineBuffer()

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)

    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code != 0:
            print(f"[错误] 连接Broker失败，原因码: {reason_code}")
            return
        print(f"[MQTT] 已连接 {settings['host']}:{settings['port']}")
        client.subscribe(settings["telemetry_topic"], qos=settings["telemetry_qos"])
        client.subscribe(settings["command_topic"], qos=settings["command_qos"])

        if gateway.mode == "FALLBACK":
            gateway.reconnect_cloud()
            span = offline.sequence_span
            gaps = offline.missing_sequences()
            print(f"[恢复事件] 链路恢复，网关进入 RESYNC，待补传 {len(offline)} 条")

            # 第一步：先同步当前状态，供云端基于新快照重新调度（第15章）。
            client.publish(settings["telemetry_topic"], json.dumps({
                "event": "resync_required",
                "mode": gateway.mode,
                "latest_snapshot_seq": gateway.latest_version,
                "offline_record_count": len(offline),
                "offline_seq_span": list(span),
                "offline_missing_sequences": gaps,
            }, ensure_ascii=False), qos=settings["telemetry_qos"])

            # 第二步：按 edge_seq 升序补传历史记录。带 replay 标记，
            # 云端只作审计入库，绝不能因为补传而重跑过去的调度。
            backlog = offline.drain()
            for record in backlog:
                client.publish(settings["telemetry_topic"],
                               json.dumps(record, ensure_ascii=False),
                               qos=settings["telemetry_qos"])
            if backlog:
                print(f"[状态同步] 已按序补传 {len(backlog)} 条断网期间记录"
                      f"（edge_seq {span[0]}~{span[1]}，缺口 {gaps or '无'}）")

    def on_disconnect(client, userdata, disconnect_flags, reason_code, properties):
        print(f"[警告] 与Broker断开，原因码: {reason_code}")
        gateway.disconnect_cloud(reason="broker_disconnected")
        plan = router.local_schedule()
        if plan is None:
            print("[边缘自治] 本地没有可用车辆状态，本轮不调度（不猜车辆）")
        else:
            print(f"[边缘自治] 本地受限EDF计划: {plan}")
            payload = {"event": "offline_schedule", "mode": gateway.mode, "plan": plan}
            # 断网期间先入补传缓冲，恢复后按 edge_seq 顺序补传（第15章）。
            offline.append(payload, edge_seq=recorder.last_sequence)
            client.publish(settings["telemetry_topic"],
                           json.dumps(payload, ensure_ascii=False),
                           qos=settings["telemetry_qos"])

    def on_message(client, userdata, message):
        if message.topic == settings["telemetry_topic"]:
            try:
                router.handle_telemetry(message.payload)
            except ValueError as error:
                print(f"[错误] 遥测处理失败: {error}")
            return

        ack = router.handle_command(message.payload)
        print(f"[回执] {ack['status']} command_id={ack.get('command_id')}")
        client.publish(settings["ack_topic"], json.dumps(ack, ensure_ascii=False),
                       qos=settings["command_qos"])

    client.on_connect = on_connect
    client.on_message = on_message
    client.on_disconnect = on_disconnect
    client.reconnect_delay_set(min_delay=1, max_delay=5)

    print(f"边缘网关节点启动，run_id={run_id}，容量{config['capacity_kw']}kW")
    client.connect(settings["host"], settings["port"], settings["keepalive"])

    def _stop(signum, frame):
        print("收到停止信号，断开Broker")
        client.disconnect()
        sys.exit(0)

    signal.signal(signal.SIGINT, _stop)
    client.loop_forever()


if __name__ == "__main__":
    main()
