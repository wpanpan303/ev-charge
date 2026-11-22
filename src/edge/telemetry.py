"""A设备遥测发送层：只发送当前执行报告，不接收控制或实现云端业务。

DeviceTelemetryPublisher.publish_report(engine.execution_report())是正式接入点。
网络以有界同步轮询处理，不另起仿真时钟或MQTT后台线程。QoS0发送完成
只表示本机socket已写出，不能据此声明云端收到或数据库已保存。
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import time
from typing import Any, Callable, Mapping
import uuid

from src.common.config import PROJECT_ROOT, config_summary, load_config
from src.common.schemas import PublicSnapshot, PublicVehicle, utc_time


REPORT_FIELDS = {"schema_version", "run_id", "snapshot_seq", "execution_seq", "sim_time_utc",
                 "public_snapshot", "command_id", "site_power_kw", "capacity_kw", "vehicles"}
VEHICLE_FIELDS = set(PublicVehicle.__dataclass_fields__)
EXECUTION_VEHICLE_FIELDS = VEHICLE_FIELDS | {"actual_power_kw", "excess_delivered_kwh"}


def _nonnegative(value: Any, label: str) -> float:
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value < 0):
        raise ValueError(f"{label}必须是有限非负数")
    return float(value)


def _positive_timeout(value: Any) -> float:
    value = _nonnegative(value, "墙钟超时")
    if value == 0:
        raise ValueError("墙钟超时必须大于0")
    return value


def encode_execution_report(report: Mapping[str, Any]) -> bytes:
    """按现有执行报告白名单验证后编码；遇到私有/未知字段整单拒绝。"""
    if not isinstance(report, dict) or set(report) != REPORT_FIELDS:
        raise ValueError("执行报告字段必须与现有白名单一致")
    if type(report["schema_version"]) is not int or report["schema_version"] != 1:
        raise ValueError("执行报告schema_version必须为整数1")
    for name in ("snapshot_seq", "execution_seq"):
        if type(report[name]) is not int or report[name] < 1:
            raise ValueError(f"执行报告{name}必须为正整数")
    command = report["command_id"]
    if command is not None and (not isinstance(command, str) or not command.strip()):
        raise ValueError("执行报告command_id必须为空或非空字符串")
    snapshot = PublicSnapshot.from_dict(report["public_snapshot"])
    moment = utc_time(report["sim_time_utc"])
    if (report["run_id"] != snapshot.run_id or report["snapshot_seq"] != snapshot.snapshot_seq
            or moment != utc_time(snapshot.sim_time_utc)):
        raise ValueError("执行报告与公开快照的运行、序号或时刻不匹配")
    capacity = _nonnegative(report["capacity_kw"], "capacity_kw")
    site_power = _nonnegative(report["site_power_kw"], "site_power_kw")
    if capacity != snapshot.capacity_kw:
        raise ValueError("执行报告与公开快照的容量不匹配")
    if not isinstance(report["vehicles"], list):
        raise ValueError("执行报告vehicles必须是列表")
    known = {vehicle.session_id: vehicle.to_dict() for vehicle in snapshot.vehicles}
    seen: set[str] = set()
    powers = []
    for row in report["vehicles"]:
        if not isinstance(row, dict) or set(row) != EXECUTION_VEHICLE_FIELDS:
            raise ValueError("执行车辆字段必须与现有白名单一致")
        public = PublicVehicle.from_dict({key: row[key] for key in VEHICLE_FIELDS})
        if public.session_id in seen or public.session_id not in known:
            raise ValueError("执行报告包含重复或非当前会话")
        seen.add(public.session_id)
        expected = known[public.session_id]
        if any(row[key] != expected[key] for key in VEHICLE_FIELDS - {"state"}):
            raise ValueError("执行车辆与公开快照的已知字段不匹配")
        power = _nonnegative(row["actual_power_kw"], "actual_power_kw")
        excess = _nonnegative(row["excess_delivered_kwh"], "excess_delivered_kwh")
        if power > public.max_power_kw:
            raise ValueError("执行功率超过单车上限")
        if power > 0:
            if public.state != "CHARGING" or command is None:
                raise ValueError("实际供电必须关联充电状态和当前命令")
        elif public.state != expected["state"]:
            raise ValueError("零功率车辆状态与当前快照不匹配")
        if not math.isclose(excess, max(public.delivered_energy_kwh - (public.target_energy_kwh or 0), 0),
                            rel_tol=1e-12, abs_tol=1e-9):
            raise ValueError("超额交付记录与当前目标不匹配")
        powers.append(power)
    if seen != set(known):
        raise ValueError("执行报告遗漏当前车辆")
    try:
        total = math.fsum(powers)
    except OverflowError as exc:
        raise ValueError("执行报告功率合计超出表示范围") from exc
    if not math.isclose(total, site_power, rel_tol=1e-12, abs_tol=1e-9):
        raise ValueError("站点功率与单车实际功率合计不一致")
    return json.dumps(report, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")


def _new_client():
    try:
        import paho.mqtt.client as mqtt
    except ImportError as exc:
        raise RuntimeError("缺少paho-mqtt，请按requirements-lock.txt安装") from exc
    return mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                       client_id="a-telemetry-" + uuid.uuid4().hex[:16], protocol=mqtt.MQTTv311)


class DeviceTelemetryPublisher:
    """只发布遥测。使用者负责在唯一引擎推进后传入其execution_report()。

    connect()/publish_report()都有墙钟超时；不启动线程、不自动重发旧状态。
    close()有界清理socket。本类不订阅命令，不生成ACK，不判断云端入库。
    """

    def __init__(self, config: dict, *, timeout_wall_seconds: float = 5.0,
                 topic: str | None = None, client_factory: Callable | None = None):
        mqtt = config["mqtt"]
        self.timeout = _positive_timeout(timeout_wall_seconds)
        if mqtt["host"] != "127.0.0.1":
            raise ValueError("基础版遥测只连接127.0.0.1")
        if type(mqtt["port"]) is not int or not 1 <= mqtt["port"] <= 65535:
            raise ValueError("MQTT端口无效")
        if type(mqtt["keepalive_seconds"]) is not int or not 1 <= mqtt["keepalive_seconds"] <= 65535:
            raise ValueError("MQTT keepalive无效")
        if type(mqtt["telemetry_qos"]) is not int or mqtt["telemetry_qos"] not in {0, 1, 2}:
            raise ValueError("遥测QoS无效")
        base = mqtt["topics"]["telemetry"]
        if (not isinstance(base, str) or not base or base != base.strip()
                or any(char in base for char in ("+", "#", "\x00", "\r", "\n"))):
            raise ValueError("遥测主题无效")
        self.topic = base if topic is None else topic
        if self.topic != base and not (isinstance(self.topic, str)
                and re.fullmatch(re.escape(base) + r"/a_check/[0-9a-f]{32}", self.topic)):
            raise ValueError("主题覆盖只允许独立的A自检主题")
        self.host, self.port, self.keepalive = mqtt["host"], mqtt["port"], mqtt["keepalive_seconds"]
        self.qos = mqtt["telemetry_qos"]
        self._factory = client_factory or _new_client
        self._client = None
        self._connected = False
        self._connection_result: bool | None = None
        self._closed = False

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        self._connection_result = reason_code == 0
        self._connected = self._connection_result

    def _on_disconnect(self, client, userdata, flags, reason_code, properties):
        self._connected = False

    def _pump_until(self, predicate: Callable[[], bool], label: str) -> None:
        deadline = time.monotonic() + self.timeout
        while not predicate():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"{label}墙钟超时")
            if self._client.loop(timeout=min(0.05, remaining)) != 0:
                raise RuntimeError(f"{label}时MQTT网络连接失败")

    def connect(self) -> None:
        if self._closed:
            raise RuntimeError("遥测发送器已关闭，请创建新实例")
        if self._connected:
            return
        if self._client is not None:
            raise RuntimeError("遥测发送器连接状态无效")
        try:
            self._client = self._factory()
            self._client.on_connect = self._on_connect
            self._client.on_disconnect = self._on_disconnect
            self._client.connect_timeout = self.timeout
            code = self._client.connect(self.host, self.port, self.keepalive)
            if code != 0:
                raise RuntimeError("MQTT连接请求未成功提交")
            self._pump_until(lambda: self._connection_result is not None, "连接MQTT")
            if not self._connected:
                raise RuntimeError("Broker拒绝遥测连接")
        except (OSError, ValueError, RuntimeError, TimeoutError):
            self.close()
            raise

    def publish_report(self, report: Mapping[str, Any]) -> dict:
        payload = encode_execution_report(report)
        if not self._connected or self._client is None or self._closed:
            raise RuntimeError("请先成功connect，再发送设备遥测")
        try:
            info = self._client.publish(self.topic, payload, qos=self.qos, retain=False)
            if info.rc != 0:
                raise RuntimeError("MQTT遥测发送请求失败")
            self._pump_until(info.is_published, "发送MQTT遥测")
        except (OSError, ValueError, RuntimeError, TimeoutError):
            self.close()
            raise
        return {"status": "sent", "topic": self.topic, "qos": self.qos, "retain": False,
                "payload_bytes": len(payload), "message_id": info.mid,
                "run_id": report["run_id"], "snapshot_seq": report["snapshot_seq"],
                "execution_seq": report["execution_seq"],
                "delivery": "socket_write_completed" if self.qos == 0 else "broker_acknowledged",
                "cloud_persisted": False}

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        client, self._client = self._client, None
        if client is None:
            return
        deadline = time.monotonic() + min(self.timeout, 1.0)
        try:
            client.disconnect()
            while client.socket() is not None and time.monotonic() < deadline:
                if client.loop(timeout=min(0.05, max(0, deadline - time.monotonic()))) != 0:
                    break
        except (OSError, ValueError, RuntimeError):
            pass
        finally:
            self._connected = False
            try:
                sock = client.socket()
                if sock is not None:
                    sock.close()
            except (OSError, ValueError, RuntimeError):
                pass

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()


def _fixture_reports() -> list[dict]:
    """自检仅在内存使用人工三车，用既有唯一引擎产生真实格式的执行报告。"""
    from src.common.control import PowerPlan
    from src.data.normalize import normalize, strict_loads
    from src.edge.engine import SimulationEngine
    folder = PROJECT_ROOT / "data/fixtures"
    case = strict_loads((folder / "three_cars_case.json").read_text(encoding="utf-8-sig"))
    sessions = strict_loads((folder / case["sessions_file"]).read_text(encoding="utf-8-sig"))
    model = SimulationEngine(normalize(sessions)["events"], run_id="a-mqtt-check-" + uuid.uuid4().hex,
                             **case["model"])
    snapshot = model.start()
    before = model.execution_report()
    manual = case["manual_schedule"][0]
    model.apply_validated_plan(PowerPlan(
        run_id=snapshot.run_id, command_id="a-check-manual-only", snapshot_seq=snapshot.snapshot_seq,
        plan_version=1, valid_from_sim=snapshot.sim_time_utc,
        expires_at_sim=model.next_decision_time(),
        power_kw={vehicle.session_id: manual["power_kw"].get(vehicle.session_id, 0.0)
                  for vehicle in snapshot.vehicles}))
    return [before, model.execution_report()]


def loopback_check(config: dict, *, timeout_wall_seconds: float = 5.0) -> dict:
    """独立订阅者逐字节核对，不污染正式主题，不证明云端入库或B/C闭环。"""
    import paho.mqtt.client as mqtt
    timeout = _positive_timeout(timeout_wall_seconds)
    topic = config["mqtt"]["topics"]["telemetry"] + "/a_check/" + uuid.uuid4().hex
    reports = _fixture_reports()
    expected = [encode_execution_report(report) for report in reports]
    received: list[bytes] = []
    connected: bool | None = None
    subscribed: bool | None = None
    subscriber = _new_client()

    def on_connect(client, userdata, flags, reason_code, properties):
        nonlocal connected
        connected = reason_code == 0

    def on_subscribe(client, userdata, mid, reason_codes, properties):
        nonlocal subscribed
        subscribed = bool(reason_codes) and all(not reason.is_failure for reason in reason_codes)

    def on_message(client, userdata, message):
        if message.topic == topic:
            received.append(bytes(message.payload))

    def wait_for(predicate, label):
        deadline = time.monotonic() + timeout
        while not predicate():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"A遥测自检{label}超时")
            if subscriber.loop(timeout=min(0.05, remaining)) != mqtt.MQTT_ERR_SUCCESS:
                raise RuntimeError(f"A遥测自检{label}时连接失败")

    subscriber.on_connect, subscriber.on_subscribe, subscriber.on_message = on_connect, on_subscribe, on_message
    subscriber.connect_timeout = timeout
    publisher = DeviceTelemetryPublisher(config, timeout_wall_seconds=timeout, topic=topic)
    try:
        if subscriber.connect(config["mqtt"]["host"], config["mqtt"]["port"],
                              config["mqtt"]["keepalive_seconds"]) != mqtt.MQTT_ERR_SUCCESS:
            raise RuntimeError("A遥测自检订阅连接请求失败")
        wait_for(lambda: connected is not None, "连接")
        if not connected:
            raise RuntimeError("Broker拒绝A遥测自检订阅连接")
        code, mid = subscriber.subscribe(topic, qos=1)
        if code != mqtt.MQTT_ERR_SUCCESS:
            raise RuntimeError("A遥测自检订阅请求失败")
        wait_for(lambda: subscribed is not None, "订阅")
        if not subscribed:
            raise RuntimeError("Broker拒绝A遥测自检订阅")
        publisher.connect()
        sent = []
        for report in reports:
            sent.append(publisher.publish_report(report))
            wait_for(lambda: len(received) >= len(sent), "接收")
        if received != expected:
            raise ValueError("A遥测自检接收字节与原始公开执行报告不一致")
        return {"status": "passed", "checked_at_utc": datetime.now(timezone.utc).isoformat(),
                "data_mode": "fixture", "topic": topic, "retain": False,
                "message_count": len(sent), "received_bytes_match": True,
                "messages_sha256": [hashlib.sha256(payload).hexdigest() for payload in received],
                "transport": sent, "cloud_persisted": False,
                "conclusion": "仅验证A设备→本机broker→独立订阅者；不等于C入库或B/C完整闭环"}
    finally:
        publisher.close()
        try:
            subscriber.disconnect()
            if subscriber.socket() is not None:
                subscriber.loop(timeout=min(timeout, 0.05))
        except (OSError, ValueError, RuntimeError):
            pass
        finally:
            try:
                sock = subscriber.socket()
                if sock is not None:
                    sock.close()
            except (OSError, ValueError, RuntimeError):
                pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="A设备遥测：配置检查或人工样例独立MQTT实收发")
    parser.add_argument("--config", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check-config", action="store_true")
    mode.add_argument("--loopback-check", action="store_true")
    parser.add_argument("--timeout-wall-seconds", type=float, default=5.0)
    args = parser.parse_args(argv)
    output = None
    try:
        config = load_config(args.config)
        if args.check_config:
            print(json.dumps(config_summary(config), ensure_ascii=True, indent=2))
            return 0
        from src.data.normalize import atomic_write, json_text
        output = config["paths"]["runs_dir"] / "A_report/mqtt_check.json"
        output.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(output, json_text({"status": "in_progress"}).encode("utf-8"))
        report = loopback_check(config, timeout_wall_seconds=args.timeout_wall_seconds)
        atomic_write(output, json_text(report).encode("utf-8"))
        print(json.dumps({"status": report["status"], "message_count": report["message_count"],
                          "report": str(output), "conclusion": report["conclusion"]}, ensure_ascii=True))
        return 0
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, ImportError, OverflowError) as exc:
        if output is not None:
            from src.data.normalize import atomic_write, json_text
            try:
                atomic_write(output, json_text({"status": "failed", "error": str(exc)}).encode("utf-8"))
            except OSError:
                print("A遥测检查失败报告未能写入，请检查输出目录权限。")
        print(f"A设备遥测检查失败：{exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
