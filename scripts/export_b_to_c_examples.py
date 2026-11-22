"""从真实运行记录里导出 B→C 交接用的消息样例，并生成一条真实拒绝回执。

不手写样例，避免"文档和代码不一致"：所有 JSON 都来自实际运行或实际网关调用。
"""
from __future__ import annotations

import json
import pathlib
import sys

sys.path.insert(0, r"D:\ev-charge")

from src.algorithms import schedule
from src.common.schemas import PublicSnapshot
from src.edge.gateway import EdgeGateway
from src.edge.plan_builder import build_plan_message

REPO = pathlib.Path(r"D:\ev-charge")
OUT = REPO / "examples" / "b_to_c"
OUT.mkdir(parents=True, exist_ok=True)


def dump(name: str, payload) -> None:
    (OUT / name).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8", newline="\n")
    print(f"写出 examples/b_to_c/{name}")


# 1) 真实 run 里的命令与回执
run_dir = REPO / "runs" / "b_cap6" / "b_fixture_edf"
commands = [json.loads(line) for line in
            (run_dir / "commands.jsonl").read_text(encoding="utf-8").splitlines() if line]
acks = [json.loads(line) for line in
        (run_dir / "acks.jsonl").read_text(encoding="utf-8").splitlines() if line]

dump("command_message.json", commands[0])
dump("ack_accepted.json", acks[0])

clipped = next((ack for ack in acks if ack["status"] == "ACCEPTED_CLIPPED"), None)
if clipped:
    dump("ack_accepted_clipped.json", clipped)

# 2) 用真实网关产生一条拒绝回执（同一 command_id 换内容 → 同ID异内容拒绝）
snapshot = PublicSnapshot(
    run_id="c_handoff_demo", snapshot_seq=1,
    sim_time_utc="2019-05-01T09:00:00Z", capacity_kw=6.0,
    control_period_seconds=300,
    vehicles=(
        __import__("src.common.schemas", fromlist=["PublicVehicle"]).PublicVehicle(
            "fixture_A", "P1", "2019-05-01T09:00:00Z", 2.0, 0.0,
            "2019-05-01T09:30:00Z", 6.0, "QUEUED"),
        __import__("src.common.schemas", fromlist=["PublicVehicle"]).PublicVehicle(
            "fixture_B", "P2", "2019-05-01T09:00:00Z", 4.0, 0.0,
            "2019-05-01T11:00:00Z", 6.0, "QUEUED"),
    ))

gateway = EdgeGateway(capacity_kw=6.0, run_id="c_handoff_demo")
gateway.update_local_state({
    "capacity_kw": 6.0,
    "vehicles": [
        {"id": "fixture_A", "status": "CHARGING", "remaining_kwh": 2.0, "max_power_kw": 6.0},
        {"id": "fixture_B", "status": "CHARGING", "remaining_kwh": 4.0, "max_power_kw": 6.0},
    ],
})

# 2a) 策略原始输出（C 在云端算完就长这样）
strategy_plan = schedule("edf", snapshot)
dump("strategy_output.json", {
    "note": "这是 schedule('edf', public_snapshot) 的原始返回，C 用它构造计划消息",
    "power_kw": strategy_plan,
})

# 2b) 包装成第13章消息
message = build_plan_message(snapshot, strategy_plan,
                            command_id="cloud-0001", plan_version=1)
dump("command_from_strategy.json", message)

gateway.receive_public_plan(message)

tampered = dict(message)
tampered["power_kw"] = {"fixture_A": 1.0, "fixture_B": 1.0}
rejected = gateway.receive_public_plan(tampered)
dump("ack_rejected_same_id_different_content.json", rejected)

# 3) 超容量裁剪的回执（真实网关行为）
gateway2 = EdgeGateway(capacity_kw=6.0, run_id="c_handoff_demo")
gateway2.update_local_state({"capacity_kw": 6.0, "vehicles": [
    {"id": "fixture_A", "status": "CHARGING", "remaining_kwh": 2.0, "max_power_kw": 6.0},
    {"id": "fixture_B", "status": "CHARGING", "remaining_kwh": 4.0, "max_power_kw": 6.0},
]})
clipped_ack = gateway2.receive_public_plan(
    build_plan_message(snapshot, {"fixture_A": 6.0, "fixture_B": 6.0},
                       command_id="cloud-0002", plan_version=1))
dump("ack_accepted_clipped.json", clipped_ack)

print("\n完成：所有样例均来自真实代码路径")
