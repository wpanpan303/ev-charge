"""C 视角契约测试：只用公开快照就能完成"策略 → 计划消息 → 网关受理"全过程。

这个测试模拟 C 的云端：它从 MQTT 收到公开快照，调用 B 的策略，构造计划消息发出去。
C 不需要、也不允许访问私有事件、未来拔枪或 A 的执行器内部状态。
"""
import json
import math
from pathlib import Path

import pytest

from src.algorithms import STRATEGY_NAMES, schedule
from src.common.control import PowerPlan
from src.common.schemas import PublicSnapshot
from src.edge.gateway import EdgeGateway
from src.edge.plan_builder import build_plan_message

PROJECT_ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = PROJECT_ROOT / "examples" / "b_to_c"


def snapshot_dict():
    """模拟 C 从 ev/site/telemetry 收到并已用 PublicSnapshot.from_dict 校验过的快照。"""
    return {
        "schema_version": 1,
        "run_id": "c_contract_run",
        "snapshot_seq": 1,
        "sim_time_utc": "2019-05-01T09:00:00Z",
        "capacity_kw": 6.0,
        "control_period_seconds": 300,
        "vehicles": [
            {"session_id": "fixture_A", "station_id": "P1",
             "connection_time_utc": "2019-05-01T09:00:00Z",
             "target_energy_kwh": 2.0, "delivered_energy_kwh": 0.0,
             "requested_departure_utc": "2019-05-01T09:30:00Z",
             "max_power_kw": 6.0, "state": "QUEUED"},
            {"session_id": "fixture_B", "station_id": "P2",
             "connection_time_utc": "2019-05-01T09:00:00Z",
             "target_energy_kwh": 4.0, "delivered_energy_kwh": 0.0,
             "requested_departure_utc": "2019-05-01T11:00:00Z",
             "max_power_kw": 6.0, "state": "QUEUED"},
        ],
    }


def local_state(gateway):
    return gateway.update_local_state({
        "capacity_kw": 6.0,
        "vehicles": [
            {"id": "fixture_A", "status": "CHARGING", "remaining_kwh": 2.0,
             "max_power_kw": 6.0},
            {"id": "fixture_B", "status": "CHARGING", "remaining_kwh": 4.0,
             "max_power_kw": 6.0},
        ],
    })


@pytest.mark.parametrize("strategy", [name for name in STRATEGY_NAMES if name != "asap"])
def test_cloud_side_can_produce_a_valid_plan_message(strategy):
    snapshot = PublicSnapshot.from_dict(snapshot_dict())

    plan = schedule(strategy, snapshot)
    message = build_plan_message(snapshot, plan,
                                 command_id="cloud-0001", plan_version=1)

    # 消息必须通过 B 自己的 PowerPlan 白名单，C 才能放心发出去
    assert PowerPlan.from_dict(message).to_dict() == message
    assert set(message) == {
        "schema_version", "run_id", "command_id", "snapshot_seq", "plan_version",
        "valid_from_sim", "expires_at_sim", "power_kw",
    }
    # 边上必须有会话的功率不超过站级容量，否则会被网关裁剪（不是拒绝）
    assert math.fsum(message["power_kw"].values()) <= 6.0 + 1e-9


def test_edge_accepts_what_cloud_produced():
    snapshot = PublicSnapshot.from_dict(snapshot_dict())
    gateway = EdgeGateway(capacity_kw=6.0, run_id="c_contract_run")
    local_state(gateway)

    message = build_plan_message(snapshot, schedule("edf", snapshot),
                                 command_id="cloud-0001", plan_version=1)
    ack = gateway.receive_public_plan(message)

    assert ack["status"] in {"ACCEPTED", "ACCEPTED_CLIPPED"}
    assert ack["command_id"] == "cloud-0001"
    assert ack["source"] == "cloud"
    assert ack["duplicate"] is False


def test_accepted_and_rejected_acks_share_the_same_fields():
    """C 必须能用同一套字段解析两种回执，否则落库代码要写两遍。"""
    snapshot = PublicSnapshot.from_dict(snapshot_dict())
    gateway = EdgeGateway(capacity_kw=6.0, run_id="c_contract_run")
    local_state(gateway)

    accepted = gateway.receive_public_plan(
        build_plan_message(snapshot, {"fixture_A": 4.0},
                           command_id="cloud-ok", plan_version=1))
    rejected = gateway.receive_public_plan({"bad": "message"})

    assert set(accepted) == set(rejected)


def test_duplicate_command_is_detected_by_gateway_for_c_dedup():
    snapshot = PublicSnapshot.from_dict(snapshot_dict())
    gateway = EdgeGateway(capacity_kw=6.0, run_id="c_contract_run")
    local_state(gateway)
    message = build_plan_message(snapshot, {"fixture_A": 4.0},
                                 command_id="cloud-dup", plan_version=1)

    first = gateway.receive_public_plan(message)
    again = gateway.receive_public_plan(message)

    assert first["duplicate"] is False
    assert again["duplicate"] is True
    assert again["accepted_power_kw"] == first["accepted_power_kw"]


def test_over_capacity_plan_is_clipped_not_rejected():
    snapshot = PublicSnapshot.from_dict(snapshot_dict())
    gateway = EdgeGateway(capacity_kw=6.0, run_id="c_contract_run")
    local_state(gateway)

    ack = gateway.receive_public_plan(build_plan_message(
        snapshot, {"fixture_A": 6.0, "fixture_B": 6.0},
        command_id="cloud-clip", plan_version=1))

    assert ack["status"] == "ACCEPTED_CLIPPED"
    assert math.fsum(ack["accepted_power_kw"].values()) <= 6.0


def test_handoff_examples_are_real_and_current():
    """examples/b_to_c 下的样例必须能被当前代码原样解析，防止文档与代码漂移。"""
    if not EXAMPLES.exists():
        pytest.skip("样例目录不在，先跑 scripts/export_b_to_c_examples.py")

    command = json.loads((EXAMPLES / "command_message.json").read_text(encoding="utf-8"))
    assert PowerPlan.from_dict(command).to_dict() == command

    ack = json.loads((EXAMPLES / "ack_accepted.json").read_text(encoding="utf-8"))
    assert {"command_id", "status", "accepted_power_kw", "gateway_mode"} <= set(ack)

    rejected = json.loads(
        (EXAMPLES / "ack_rejected_same_id_different_content.json").read_text(encoding="utf-8"))
    assert rejected["status"] == "REJECTED"
    assert set(rejected) == set(ack), "两种回执字段必须一致"
