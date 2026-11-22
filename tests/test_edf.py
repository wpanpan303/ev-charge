from src.algorithms.edf import schedule_edf


def test_empty_vehicles_returns_empty_plan():
    snapshot = {
        "capacity_kw": 10.0,
        "vehicles": [],
    }

    assert schedule_edf(snapshot) == {}


def test_vehicle_with_earlier_departure_gets_power_first():
    snapshot = {
        "capacity_kw": 10.0,
        "vehicles": [
            {
                "id": "late",
                "departure_time": "2026-11-17T11:00:00Z",
                "max_power_kw": 6.0,
            },
            {
                "id": "early",
                "departure_time": "2026-11-17T10:00:00Z",
                "max_power_kw": 6.0,
            },
        ],
    }

    plan = schedule_edf(snapshot)

    assert plan == {
        "late": 4.0,
        "early": 6.0,
    }


def test_connection_time_breaks_departure_tie():
    snapshot = {
        "capacity_kw": 6.0,
        "vehicles": [
            {
                "id": "B",
                "session_id": "B",
                "connection_time": "2026-11-17T09:00:00Z",
                "departure_time": "2026-11-17T11:00:00Z",
                "max_power_kw": 6.0,
            },
            {
                "id": "A",
                "session_id": "A",
                "connection_time": "2026-11-17T08:00:00Z",
                "departure_time": "2026-11-17T11:00:00Z",
                "max_power_kw": 6.0,
            },
        ],
    }

    plan = schedule_edf(snapshot)

    assert plan == {
        "B": 0.0,
        "A": 6.0,
    }


def test_session_id_breaks_complete_time_tie():
    snapshot = {
        "capacity_kw": 6.0,
        "vehicles": [
            {
                "id": "B",
                "session_id": "B",
                "connection_time": "2026-11-17T08:00:00Z",
                "departure_time": "2026-11-17T11:00:00Z",
                "max_power_kw": 6.0,
            },
            {
                "id": "A",
                "session_id": "A",
                "connection_time": "2026-11-17T08:00:00Z",
                "departure_time": "2026-11-17T11:00:00Z",
                "max_power_kw": 6.0,
            },
        ],
    }

    plan = schedule_edf(snapshot)

    assert plan == {
        "B": 0.0,
        "A": 6.0,
    }


def test_ineligible_vehicles_receive_zero_power():
    snapshot = {
        "capacity_kw": 6.0,
        "vehicles": [
            {
                "id": "waiting",
                "status": "WAITING",
                "remaining_kwh": 4.0,
                "departure_time": "2026-11-17T08:00:00Z",
                "max_power_kw": 6.0,
            },
            {
                "id": "completed",
                "status": "TARGET_MET",
                "remaining_kwh": 0.0,
                "departure_time": "2026-11-17T09:00:00Z",
                "max_power_kw": 6.0,
            },
            {
                "id": "gone",
                "status": "DISCONNECTED",
                "remaining_kwh": 3.0,
                "departure_time": "2026-11-17T10:00:00Z",
                "max_power_kw": 6.0,
            },
            {
                "id": "active",
                "status": "CHARGING",
                "remaining_kwh": 4.0,
                "departure_time": "2026-11-17T11:00:00Z",
                "max_power_kw": 6.0,
            },
        ],
    }

    plan = schedule_edf(snapshot)

    assert plan == {
        "waiting": 0.0,
        "completed": 0.0,
        "gone": 0.0,
        "active": 6.0,
    }


def test_vehicle_limits_and_site_capacity_are_respected():
    snapshot = {
        "capacity_kw": 10.0,
        "vehicles": [
            {
                "id": "A",
                "departure_time": "2026-11-17T10:00:00Z",
                "max_power_kw": 3.0,
            },
            {
                "id": "B",
                "departure_time": "2026-11-17T11:00:00Z",
                "max_power_kw": 8.0,
            },
        ],
    }

    plan = schedule_edf(snapshot)

    assert plan == {
        "A": 3.0,
        "B": 7.0,
    }
    assert sum(plan.values()) <= snapshot["capacity_kw"]