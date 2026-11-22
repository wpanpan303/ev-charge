"""临时兼容层的契约测试：字段白名单必须与A的交接文档一致。"""
import pytest

from src.common.schemas import PublicSnapshot, PublicVehicle, utc_time


# 字段白名单直接取自A的dataclass定义，替换正式文件后自动跟踪，不另抄一份。
SNAPSHOT_FIELDS = set(PublicSnapshot.__dataclass_fields__)
VEHICLE_FIELDS = set(PublicVehicle.__dataclass_fields__)


def vehicle(session_id="fixture_A", station_id="P1", **overrides):
    fields = {
        "session_id": session_id,
        "station_id": station_id,
        "connection_time_utc": "2019-05-01T09:00:00Z",
        "target_energy_kwh": 2.0,
        "delivered_energy_kwh": 0.0,
        "requested_departure_utc": "2019-05-01T09:30:00Z",
        "max_power_kw": 6.0,
        "state": "QUEUED",
    }
    fields.update(overrides)
    return PublicVehicle(**fields)


def snapshot(vehicles=None):
    return PublicSnapshot(
        run_id="fixture_device_check",
        snapshot_seq=1,
        sim_time_utc="2019-05-01T09:00:00Z",
        capacity_kw=6.0,
        control_period_seconds=300,
        vehicles=tuple(vehicles if vehicles is not None else [vehicle()]),
    )


def test_to_dict_matches_documented_whitelist():
    assert set(snapshot().to_dict()) == SNAPSHOT_FIELDS
    assert set(vehicle().to_dict()) == VEHICLE_FIELDS
    assert VEHICLE_FIELDS == {
        "session_id", "station_id", "connection_time_utc", "target_energy_kwh",
        "delivered_energy_kwh", "requested_departure_utc", "max_power_kw", "state",
    }


def test_round_trip_through_dict():
    original = snapshot([vehicle(), vehicle("fixture_B", "P2", target_energy_kwh=4.0)])
    restored = PublicSnapshot.from_dict(original.to_dict())
    assert restored == original
    assert restored.to_dict() == original.to_dict()


def test_extra_or_missing_fields_are_rejected():
    payload = snapshot().to_dict()

    with_extra = dict(payload, actual_power_kw=3.0)
    with pytest.raises(ValueError):
        PublicSnapshot.from_dict(with_extra)

    missing = {key: value for key, value in payload.items() if key != "capacity_kw"}
    with pytest.raises(ValueError):
        PublicSnapshot.from_dict(missing)

    bad_vehicle = dict(payload)
    bad_vehicle["vehicles"] = [dict(payload["vehicles"][0], extra=1)]
    with pytest.raises(ValueError):
        PublicSnapshot.from_dict(bad_vehicle)


def test_naive_time_is_rejected():
    with pytest.raises(ValueError):
        utc_time("2019-05-01T09:00:00")

    with pytest.raises(ValueError):
        PublicSnapshot(
            run_id="r", snapshot_seq=1, sim_time_utc="2019-05-01T09:00:00",
            capacity_kw=6.0, control_period_seconds=300, vehicles=())


def test_duplicate_station_or_session_is_rejected():
    with pytest.raises(ValueError):
        snapshot([vehicle(), vehicle("fixture_B", "P1")])

    with pytest.raises(ValueError):
        snapshot([vehicle(), vehicle("fixture_A", "P2")])


def test_waiting_vehicle_has_no_target():
    waiting = vehicle(state="WAITING", target_energy_kwh=None,
                      requested_departure_utc=None)
    assert waiting.to_dict()["target_energy_kwh"] is None

    with pytest.raises(ValueError):
        vehicle(state="WAITING", target_energy_kwh=1.0)


def test_negative_energy_and_zero_power_cap_are_rejected():
    with pytest.raises(ValueError):
        vehicle(delivered_energy_kwh=-0.5)

    with pytest.raises(ValueError):
        vehicle(max_power_kw=0.0)


def test_serialized_time_is_utc_with_z_suffix():
    assert snapshot().to_dict()["sim_time_utc"].endswith("Z")
    assert utc_time("2019-05-01T09:00:00Z").isoformat().startswith("2019-05-01T09:00:00")
