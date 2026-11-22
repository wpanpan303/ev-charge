"""B 自测（第13章）：真连 broker，验证网关能接收云端计划并回执。

这条验证**不需要等 C**：用 A 的 `src.common.broker` 起本地 Mosquitto，本脚本拉起
真实 `edge_node` 子进程，再用 paho 发布一条 PowerPlan，断言：

1. 收到 `ev/site/ack`，且 `status=ACCEPTED`、`source=cloud`、字段齐全；
2. 重复同一 `command_id` 同内容 → `duplicate=true`（幂等，不重复执行）；
3. 同一 `command_id` 换内容 → `REJECTED`（同ID异内容）；
4. 边缘事件日志里落下了 `cloud_plan_accepted` 与 `cloud_plan_rejected`。

用法（在项目根目录）：

    .\\.venv\\Scripts\\python.exe scripts\\b_mqtt_smoke.py
    .\\.venv\\Scripts\\python.exe scripts\\b_mqtt_smoke.py --keep-logs

退出码 0 表示通过；非 0 时打印 broker 与 edge 的日志尾部，便于定位。
"""
from __future__ import annotations

import argparse
import json
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from uuid import uuid4

import paho.mqtt.client as mqtt

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.common.config import load_config  # noqa: E402

RUN_ID = f"b_mqtt_smoke_{uuid4().hex[:8]}"
READY_COMMAND = "smoke-ready"


def wait_port(host: str, port: int, *, timeout: float = 20.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=1.0):
                return True
        except OSError:
            time.sleep(0.2)
    return False


def kill_tree(process) -> None:
    if process is None or process.poll() is not None:
        return
    try:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)],
                       capture_output=True, timeout=15)
    except Exception:  # noqa: BLE001 - 清理失败不应掩盖测试结果
        process.terminate()


def tail(path: Path, lines: int = 20) -> str:
    if not path.exists():
        return f"(没有日志文件 {path})"
    content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return "\n".join(content[-lines:])


def plan_message(*, command_id: str, power_kw: dict, plan_version: int = 1) -> dict:
    return {
        "schema_version": 1,
        "run_id": RUN_ID,
        "command_id": command_id,
        "snapshot_seq": 1,
        "plan_version": plan_version,
        "valid_from_sim": "2019-05-01T09:00:00Z",
        "expires_at_sim": "2019-05-01T09:05:00Z",
        "power_kw": power_kw,
    }


class AckCollector:
    def __init__(self) -> None:
        self.messages: list[dict] = []
        self._event = threading.Event()
        self.subscribed = threading.Event()
        self.edge_ready = threading.Event()

    def on_subscribe(self, client, userdata, mid, reason_codes, properties) -> None:
        if reason_codes and not any(code.is_failure for code in reason_codes):
            self.subscribed.set()

    def on_message(self, client, userdata, message) -> None:
        try:
            ack = json.loads(message.payload)
        except json.JSONDecodeError:
            ack = {"__invalid__": message.payload[:200].decode("utf-8", "replace")}
        if isinstance(ack, dict) and ack.get("command_id") == READY_COMMAND:
            self.edge_ready.set()
            return
        self.messages.append(ack)
        self._event.set()

    def wait(self, count: int, *, timeout: float = 20.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if len(self.messages) >= count:
                return True
            self._event.wait(0.2)
            self._event.clear()
        return len(self.messages) >= count


def main() -> int:
    parser = argparse.ArgumentParser(description="B 的 MQTT 网关自测")
    parser.add_argument("--keep-logs", action="store_true", help="保留临时日志便于查看")
    args = parser.parse_args()

    config = load_config()
    host = config["mqtt"]["host"]
    port = int(config["mqtt"]["port"])
    topics = config["mqtt"]["topics"]

    log_dir = PROJECT_ROOT / "runs" / "b_mqtt_smoke"
    log_dir.mkdir(parents=True, exist_ok=True)
    broker_log = log_dir / "broker.log"
    edge_log = log_dir / "edge.log"
    for path in (broker_log, edge_log):
        path.write_text("", encoding="utf-8")

    broker = edge = None
    client = None
    failures: list[str] = []
    try:
        print(f"[1/5] 启动 broker {host}:{port} ...")
        with broker_log.open("w", encoding="utf-8") as handle:
            broker = subprocess.Popen(
                [sys.executable, "-m", "src.common.broker", "--start"],
                cwd=PROJECT_ROOT, stdout=handle, stderr=subprocess.STDOUT)
        if not wait_port(host, port):
            print("   FAIL：broker 没起来，日志尾部：")
            print(tail(broker_log))
            return 2
        print("   OK：端口已监听")

        print(f"[2/5] 启动 edge_node（run_id={RUN_ID}）...")
        with edge_log.open("w", encoding="utf-8") as handle:
            edge = subprocess.Popen(
                [sys.executable, "-m", "src.edge.edge_node", "--run-id", RUN_ID],
                cwd=PROJECT_ROOT, stdout=handle, stderr=subprocess.STDOUT)
        print("[3/5] 连 broker 发一条 PowerPlan ...")
        collector = AckCollector()
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        client.on_message = collector.on_message
        client.on_subscribe = collector.on_subscribe
        client.connect(host, port, 30)
        client.subscribe(topics["ack"], qos=1)
        client.loop_start()
        if not collector.subscribed.wait(10):
            print("   FAIL：Broker 未确认回执订阅")
            return 2

        # 探针只有命令编号，网关会回绝，不会应用功率或占用正式计划版本。
        probe = json.dumps({"command_id": READY_COMMAND})
        deadline = time.monotonic() + 20
        while edge.poll() is None and time.monotonic() < deadline:
            client.publish(topics["command"], probe, qos=1)
            if collector.edge_ready.wait(0.25):
                break
        else:
            print("   FAIL：未收到边缘就绪回执，日志尾部：")
            print(tail(edge_log))
            return 2

        first = plan_message(command_id="smoke-0001", power_kw={"demo_A": 4.0, "demo_B": 2.0})
        client.publish(topics["command"], json.dumps(first), qos=1)
        if not collector.wait(1):
            failures.append("没收到第一条 ack")
        else:
            ack = collector.messages[0]
            print(f"   ack: status={ack.get('status')} source={ack.get('source')} "
                  f"accepted={ack.get('accepted_power_kw')}")
            for field in ("command_id", "snapshot_seq", "plan_version", "status",
                          "requested_power_kw", "accepted_power_kw", "gateway_mode"):
                if field not in ack:
                    failures.append(f"ack 缺字段 {field}")
            if ack.get("status") != "ACCEPTED":
                failures.append(f"期望 ACCEPTED，实际 {ack.get('status')}：{ack.get('reason')}")
            if ack.get("accepted_power_kw") != {"demo_A": 4.0, "demo_B": 2.0}:
                failures.append("accepted_power_kw 与发送值不一致")

        print("[4/5] 重复同一命令（幂等）...")
        client.publish(topics["command"], json.dumps(first), qos=1)
        collector.wait(2)
        if len(collector.messages) >= 2:
            second = collector.messages[1]
            print(f"   ack: duplicate={second.get('duplicate')}")
            if second.get("duplicate") is not True:
                failures.append("重复命令未命中幂等（duplicate 应为 true）")
        else:
            failures.append("重复命令没收到 ack")

        print("[5/5] 同 ID 换内容（应拒绝）...")
        tampered = plan_message(command_id="smoke-0001",
                                power_kw={"demo_A": 1.0}, plan_version=2)
        client.publish(topics["command"], json.dumps(tampered), qos=1)
        collector.wait(3)
        if len(collector.messages) >= 3:
            third = collector.messages[2]
            print(f"   ack: status={third.get('status')} reason={third.get('reason')}")
            if third.get("status") != "REJECTED":
                failures.append("同 ID 异内容未被拒绝")
        else:
            failures.append("同 ID 异内容没收到 ack")

        # 边缘事件日志必须留下受理与拒绝
        event_log = Path(config["paths"]["edge_log_dir"]) / f"{RUN_ID}.jsonl"
        if not event_log.exists():
            failures.append(f"没有边缘事件日志 {event_log}")
        else:
            kinds = {json.loads(line)["event_type"]
                     for line in event_log.read_text(encoding="utf-8").splitlines() if line.strip()}
            print(f"   edge 事件类型: {sorted(kinds)}")
            if "cloud_plan_accepted" not in kinds:
                failures.append("事件日志缺 cloud_plan_accepted")
            if "cloud_plan_rejected" not in kinds:
                failures.append("事件日志缺 cloud_plan_rejected")

    finally:
        if client is not None:
            try:
                client.loop_stop()
                client.disconnect()
            except Exception:  # noqa: BLE001
                pass
        kill_tree(edge)
        kill_tree(broker)

    print()
    if failures:
        print("结果：FAIL")
        for item in failures:
            print(f"  - {item}")
        print("\n--- edge.log 尾部 ---")
        print(tail(edge_log))
        print("\n--- broker.log 尾部 ---")
        print(tail(broker_log))
        return 1

    print("结果：PASS —— 网关接收云端计划、回执、幂等与同ID异内容拒绝，全部通过真实 MQTT")
    if not args.keep_logs:
        print(f"（日志保留在 {log_dir}，可删除）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
