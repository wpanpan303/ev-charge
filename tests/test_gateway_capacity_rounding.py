"""网关裁剪的边界：多车等比缩放后必须真正压回容量以内。

真实数据（同时30辆车）暴露过一类只在车轮数多时出现的缺陷：均分把
60/9 舍入成 6.666667，九辆合计 60.000003，超过站级容量 3 微瓦；
网关按比例缩放后再逐项舍入又回到同一个值，而 A 的 apply_validated_plan
对"总功率 > 容量"不做容差，整单拒绝。这里把它钉成回归测试。
"""
import math

import pytest

from src.edge.gateway import EdgeGateway


def local_state(gateway, vehicle_ids, *, capacity, max_power=7.0):
    return gateway.update_local_state({
        "capacity_kw": capacity,
        "vehicles": [
            {"id": vehicle_id, "status": "CHARGING",
             "remaining_kwh": 20.0, "max_power_kw": max_power}
            for vehicle_id in vehicle_ids
        ],
    })


@pytest.mark.parametrize("vehicle_count", [3, 7, 9, 11, 13, 30])
def test_equal_share_rounding_cannot_exceed_capacity(vehicle_count):
    capacity = 60.0
    gateway = EdgeGateway(capacity_kw=capacity)
    ids = [f"v{index}" for index in range(vehicle_count)]
    local_state(gateway, ids, capacity=capacity)

    # 模拟均分的六位小数舍入结果：每辆都向上取整。
    share = round(capacity / vehicle_count, 6)
    requested = {vehicle_id: share for vehicle_id in ids}
    if math.fsum(requested.values()) <= capacity:
        pytest.skip("该车数下舍入后不超容量，不属于本回归场景")

    gateway.receive_cloud_plan(requested, snapshot_version=1, command_id="cmd-round")

    total = math.fsum(gateway.current_plan.values())
    assert total <= capacity + 0.0, f"裁剪后仍超容量：{total} > {capacity}"
    assert all(power >= 0.0 for power in gateway.current_plan.values())


def test_public_plan_path_also_stays_within_capacity():
    capacity = 60.0
    gateway = EdgeGateway(capacity_kw=capacity, run_id="round-test")
    ids = [f"v{index}" for index in range(9)]
    local_state(gateway, ids, capacity=capacity)

    share = round(capacity / 9, 6)
    message = {
        "schema_version": 1, "run_id": "round-test", "command_id": "cmd-9",
        "snapshot_seq": 1, "plan_version": 1,
        "valid_from_sim": "2019-05-01T09:00:00Z",
        "expires_at_sim": "2019-05-01T09:05:00Z",
        "power_kw": {vehicle_id: share for vehicle_id in ids},
    }

    ack = gateway.receive_public_plan(message)

    assert ack["status"] in {"ACCEPTED", "ACCEPTED_CLIPPED"}
    assert math.fsum(ack["accepted_power_kw"].values()) <= capacity


@pytest.mark.parametrize("vehicle_count", [21, 23, 29])
def test_float_sum_noise_never_exceeds_capacity(vehicle_count):
    """真实数据遇到过：十进制总和正好等于容量，但 math.fsum 给出 capacity+1ULP。

    A 的引擎是严格大于即拒绝，所以这里要求裁剪结果必须严格不超过容量。
    """
    capacity = 60.0
    gateway = EdgeGateway(capacity_kw=capacity)
    ids = [f"v{index}" for index in range(vehicle_count)]
    local_state(gateway, ids, capacity=capacity)

    share = round(capacity / vehicle_count, 6)
    requested = {vehicle_id: share for vehicle_id in ids}
    gateway.receive_cloud_plan(requested, snapshot_version=1, command_id="cmd-noise")

    total = math.fsum(gateway.current_plan.values())
    assert total <= capacity, f"浮点噪声导致超容量：{total!r} > {capacity!r}"
