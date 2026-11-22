from src.edge.gateway import EdgeGateway


def test_reconnect_enters_resync_mode():
    gateway = EdgeGateway(capacity_kw=10.0)

    gateway.disconnect_cloud()
    assert gateway.mode == "FALLBACK"

    gateway.reconnect_cloud()

    assert gateway.mode == "RESYNC"


def test_stale_plan_cannot_finish_resync():
    gateway = EdgeGateway(capacity_kw=10.0)

    gateway.receive_cloud_plan(
        {"A": 4.0},
        snapshot_version=2,
        command_id="cmd-before-disconnect",
    )

    gateway.disconnect_cloud()
    gateway.reconnect_cloud()

    result = gateway.receive_cloud_plan(
        {"A": 5.0},
        snapshot_version=2,
        command_id="cmd-stale-resync",
    )

    assert result["status"] == "REJECTED"
    assert "newer" in result["reason"].lower()
    assert gateway.mode == "RESYNC"
    assert gateway.latest_version == 2


def test_newer_plan_finishes_resync():
    gateway = EdgeGateway(capacity_kw=10.0)

    gateway.receive_cloud_plan(
        {"A": 4.0},
        snapshot_version=1,
        command_id="cmd-before-disconnect",
    )

    gateway.disconnect_cloud()
    gateway.reconnect_cloud()

    assert gateway.mode == "RESYNC"

    result = gateway.receive_cloud_plan(
        {"A": 6.0},
        snapshot_version=2,
        command_id="cmd-after-resync",
    )

    assert result == {
        "status": "ACCEPTED",
        "plan": {"A": 6.0},
    }
    assert gateway.mode == "CLOUD"
    assert gateway.latest_version == 2


def test_duplicate_old_command_does_not_finish_resync():
    gateway = EdgeGateway(capacity_kw=10.0)

    original_result = gateway.receive_cloud_plan(
        {"A": 4.0},
        snapshot_version=1,
        command_id="cmd-original",
    )

    gateway.disconnect_cloud()
    gateway.reconnect_cloud()

    duplicate_result = gateway.receive_cloud_plan(
        {"A": 9.0},
        snapshot_version=99,
        command_id="cmd-original",
    )

    assert duplicate_result == original_result
    assert duplicate_result["plan"] == {"A": 4.0}
    assert gateway.mode == "RESYNC"
    assert gateway.latest_version == 1