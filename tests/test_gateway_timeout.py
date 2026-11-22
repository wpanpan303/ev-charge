from src.edge.gateway import EdgeGateway


def test_gateway_stays_in_cloud_before_deadline():
    gateway = EdgeGateway(
        capacity_kw=10.0,
        reply_timeout_wall_seconds=2.0,
    )

    gateway.begin_cloud_wait(
        snapshot_version=1,
        wall_time=100.0,
    )

    timed_out = gateway.check_cloud_timeout(
        wall_time=101.99,
    )

    assert timed_out is False
    assert gateway.mode == "CLOUD"
    assert gateway.pending_snapshot_version == 1


def test_gateway_enters_fallback_at_deadline():
    gateway = EdgeGateway(
        capacity_kw=10.0,
        reply_timeout_wall_seconds=2.0,
    )

    gateway.begin_cloud_wait(
        snapshot_version=1,
        wall_time=100.0,
    )

    timed_out = gateway.check_cloud_timeout(
        wall_time=102.0,
    )

    assert timed_out is True
    assert gateway.mode == "FALLBACK"
    assert gateway.pending_snapshot_version is None
    assert gateway.reply_deadline is None


def test_valid_cloud_plan_clears_pending_wait():
    gateway = EdgeGateway(
        capacity_kw=10.0,
        reply_timeout_wall_seconds=2.0,
    )

    gateway.begin_cloud_wait(
        snapshot_version=1,
        wall_time=100.0,
    )

    result = gateway.receive_cloud_plan(
        {"A": 5.0},
        snapshot_version=1,
        command_id="cmd-response",
    )

    assert result == {
        "status": "ACCEPTED",
        "plan": {"A": 5.0},
    }
    assert gateway.pending_snapshot_version is None
    assert gateway.reply_deadline is None

    timed_out = gateway.check_cloud_timeout(
        wall_time=103.0,
    )

    assert timed_out is False
    assert gateway.mode == "CLOUD"


def test_plan_older_than_pending_snapshot_is_rejected():
    gateway = EdgeGateway(
        capacity_kw=10.0,
        reply_timeout_wall_seconds=2.0,
    )

    gateway.begin_cloud_wait(
        snapshot_version=3,
        wall_time=100.0,
    )

    result = gateway.receive_cloud_plan(
        {"A": 5.0},
        snapshot_version=2,
        command_id="cmd-old-response",
    )

    assert result["status"] == "REJECTED"
    assert "pending snapshot" in result["reason"].lower()
    assert gateway.pending_snapshot_version == 3
    assert gateway.mode == "CLOUD"

    timed_out = gateway.check_cloud_timeout(
        wall_time=102.0,
    )

    assert timed_out is True
    assert gateway.mode == "FALLBACK"