import pytest

from src.edge.gateway import EdgeGateway


def test_accepts_plan_within_site_capacity():
    gateway = EdgeGateway(capacity_kw=10.0)

    result = gateway.receive_cloud_plan(
        {"A": 3.0, "B": 4.0},
        snapshot_version=1,
    )

    assert result == {
        "status": "ACCEPTED",
        "plan": {"A": 3.0, "B": 4.0},
    }


def test_clips_plan_that_exceeds_site_capacity():
    gateway = EdgeGateway(capacity_kw=10.0)

    result = gateway.receive_cloud_plan(
        {"A": 10.0, "B": 5.0},
        snapshot_version=1,
    )

    assert result["status"] == "ACCEPTED_CLIPPED"
    assert result["plan"]["A"] == pytest.approx(
        6.67,
        abs=0.01,
    )
    assert result["plan"]["B"] == pytest.approx(
        3.33,
        abs=0.01,
    )
    assert sum(result["plan"].values()) <= 10.0


def test_rejects_older_snapshot_version():
    gateway = EdgeGateway(capacity_kw=10.0)

    gateway.receive_cloud_plan(
        {"A": 4.0},
        snapshot_version=2,
    )

    result = gateway.receive_cloud_plan(
        {"A": 3.0},
        snapshot_version=1,
    )

    assert result["status"] == "REJECTED"
    assert "Old version" in result["reason"]


def test_rejects_cloud_plan_in_fallback_mode():
    gateway = EdgeGateway(capacity_kw=10.0)
    gateway.disconnect_cloud()

    result = gateway.receive_cloud_plan(
        {"A": 4.0},
        snapshot_version=1,
    )

    assert result["status"] == "REJECTED"
    assert result["reason"] == (
        "Gateway is in FALLBACK mode"
    )


def test_rejects_negative_power():
    gateway = EdgeGateway(capacity_kw=10.0)

    result = gateway.receive_cloud_plan(
        {"A": -1.0, "B": 5.0},
        snapshot_version=1,
    )

    assert result["status"] == "REJECTED"
    assert "power" in result["reason"].lower()


def test_rejects_nonfinite_power():
    gateway = EdgeGateway(capacity_kw=10.0)

    result = gateway.receive_cloud_plan(
        {"A": float("nan")},
        snapshot_version=1,
    )

    assert result["status"] == "REJECTED"
    assert "power" in result["reason"].lower()

def test_duplicate_command_returns_original_result():
    gateway = EdgeGateway(capacity_kw=10.0)

    first_result = gateway.receive_cloud_plan(
        {"A": 4.0},
        snapshot_version=1,
        command_id="cmd-001",
    )

    duplicate_result = gateway.receive_cloud_plan(
        {"A": 9.0},
        snapshot_version=2,
        command_id="cmd-001",
    )

    assert duplicate_result == first_result
    assert duplicate_result["plan"] == {"A": 4.0}
    assert gateway.latest_version == 1


def test_different_command_id_is_processed_normally():
    gateway = EdgeGateway(capacity_kw=10.0)

    first_result = gateway.receive_cloud_plan(
        {"A": 4.0},
        snapshot_version=1,
        command_id="cmd-001",
    )

    second_result = gateway.receive_cloud_plan(
        {"A": 7.0},
        snapshot_version=2,
        command_id="cmd-002",
    )

    assert first_result["plan"] == {"A": 4.0}
    assert second_result["plan"] == {"A": 7.0}
    assert gateway.latest_version == 2


def test_invalid_command_is_not_cached():
    gateway = EdgeGateway(capacity_kw=10.0)

    rejected_result = gateway.receive_cloud_plan(
        {"A": -1.0},
        snapshot_version=1,
        command_id="cmd-retry",
    )

    accepted_result = gateway.receive_cloud_plan(
        {"A": 5.0},
        snapshot_version=1,
        command_id="cmd-retry",
    )

    assert rejected_result["status"] == "REJECTED"
    assert accepted_result == {
        "status": "ACCEPTED",
        "plan": {"A": 5.0},
    }