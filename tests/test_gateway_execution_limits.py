import pytest

from src.edge.gateway import EdgeGateway


def active_vehicle(
    vehicle_id,
    max_power_kw=6.0,
):
    return {
        "id": vehicle_id,
        "status": "CHARGING",
        "remaining_kwh": 10.0,
        "max_power_kw": max_power_kw,
    }


def test_local_state_clips_ineligible_vehicles():
    gateway = EdgeGateway(capacity_kw=10.0)

    gateway.update_local_state(
        {
            "capacity_kw": 10.0,
            "vehicles": [
                {
                    "id": "A",
                    "status": "CHARGING",
                    "remaining_kwh": 5.0,
                    "max_power_kw": 3.0,
                },
                {
                    "id": "B",
                    "status": "WAITING",
                    "remaining_kwh": 4.0,
                    "max_power_kw": 6.0,
                },
                {
                    "id": "C",
                    "status": "TARGET_MET",
                    "remaining_kwh": 0.0,
                    "max_power_kw": 6.0,
                },
                {
                    "id": "D",
                    "status": "DISCONNECTED",
                    "remaining_kwh": 2.0,
                    "max_power_kw": 6.0,
                },
            ],
        }
    )

    result = gateway.receive_cloud_plan(
        {
            "A": 5.0,
            "B": 2.0,
            "C": 2.0,
            "D": 2.0,
            "unknown": 1.0,
        },
        snapshot_version=1,
        command_id="cmd-local-state",
    )

    assert result["status"] == "ACCEPTED_CLIPPED"
    assert result["plan"] == {
        "A": 3.0,
        "B": 0.0,
        "C": 0.0,
        "D": 0.0,
        "unknown": 0.0,
    }
    assert gateway.current_plan == result["plan"]


def test_capacity_drop_reclips_current_plan():
    gateway = EdgeGateway(capacity_kw=6.0)

    initial_state = {
        "capacity_kw": 6.0,
        "vehicles": [
            active_vehicle("A"),
            active_vehicle("B"),
        ],
    }

    gateway.update_local_state(initial_state)

    accepted = gateway.receive_cloud_plan(
        {"A": 3.0, "B": 3.0},
        snapshot_version=1,
        command_id="cmd-before-drop",
    )

    assert accepted["status"] == "ACCEPTED"

    update_result = gateway.update_local_state(
        {
            "capacity_kw": 2.0,
            "vehicles": [
                active_vehicle("A"),
                active_vehicle("B"),
            ],
        }
    )

    assert update_result["status"] == (
        "STATE_UPDATED_CLIPPED"
    )
    assert update_result["plan"]["A"] == (
        pytest.approx(1.0)
    )
    assert update_result["plan"]["B"] == (
        pytest.approx(1.0)
    )
    assert sum(
        update_result["plan"].values()
    ) <= 2.0
    assert gateway.current_plan == (
        update_result["plan"]
    )


def test_zero_capacity_stops_current_plan():
    gateway = EdgeGateway(capacity_kw=6.0)

    gateway.update_local_state(
        {
            "capacity_kw": 6.0,
            "vehicles": [
                active_vehicle("A"),
                active_vehicle("B"),
            ],
        }
    )

    gateway.receive_cloud_plan(
        {"A": 3.0, "B": 3.0},
        snapshot_version=1,
        command_id="cmd-before-zero",
    )

    update_result = gateway.update_local_state(
        {
            "capacity_kw": 0.0,
            "vehicles": [
                active_vehicle("A"),
                active_vehicle("B"),
            ],
        }
    )

    assert update_result["status"] == (
        "STATE_UPDATED_CLIPPED"
    )
    assert update_result["plan"] == {
        "A": 0.0,
        "B": 0.0,
    }
    assert gateway.current_plan == {
        "A": 0.0,
        "B": 0.0,
    }


def test_removed_vehicle_is_stopped_immediately():
    gateway = EdgeGateway(capacity_kw=6.0)

    gateway.update_local_state(
        {
            "capacity_kw": 6.0,
            "vehicles": [
                active_vehicle("A"),
                active_vehicle("B"),
            ],
        }
    )

    gateway.receive_cloud_plan(
        {"A": 3.0, "B": 3.0},
        snapshot_version=1,
        command_id="cmd-before-removal",
    )

    update_result = gateway.update_local_state(
        {
            "capacity_kw": 6.0,
            "vehicles": [
                active_vehicle("A"),
            ],
        }
    )

    assert update_result["status"] == (
        "STATE_UPDATED_CLIPPED"
    )
    assert update_result["plan"] == {
        "A": 3.0,
        "B": 0.0,
    }
    assert gateway.current_plan == {
        "A": 3.0,
        "B": 0.0,
    }