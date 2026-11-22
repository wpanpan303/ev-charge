from src.algorithms.equal_share import schedule_equal_share


def test_empty_vehicles_returns_empty_plan():
    snapshot = {
        "capacity_kw": 10.0,
        "vehicles": [],
    }

    assert schedule_equal_share(snapshot) == {}


def test_redistributes_power_after_vehicle_reaches_limit():
    snapshot = {
        "capacity_kw": 10.0,
        "vehicles": [
            {"id": "A", "max_power_kw": 2.0},
            {"id": "B", "max_power_kw": 10.0},
        ],
    }

    plan = schedule_equal_share(snapshot)

    assert plan == {"A": 2.0, "B": 8.0}
    assert sum(plan.values()) == 10.0

def test_zero_capacity_allocates_zero_power():
    snapshot = {
        "capacity_kw": 0.0,
        "vehicles": [
            {"id": "A", "max_power_kw": 6.0},
            {"id": "B", "max_power_kw": 6.0},
        ],
    }

    plan = schedule_equal_share(snapshot)

    assert plan == {"A": 0.0, "B": 0.0}


def test_total_power_does_not_exceed_capacity():
    snapshot = {
        "capacity_kw": 9.0,
        "vehicles": [
            {"id": "A", "max_power_kw": 2.0},
            {"id": "B", "max_power_kw": 4.0},
            {"id": "C", "max_power_kw": 8.0},
        ],
    }

    plan = schedule_equal_share(snapshot)

    assert plan == {
        "A": 2.0,
        "B": 3.5,
        "C": 3.5,
    }
    assert sum(plan.values()) <= snapshot["capacity_kw"]


def test_unused_capacity_when_all_vehicles_reach_limit():
    snapshot = {
        "capacity_kw": 10.0,
        "vehicles": [
            {"id": "A", "max_power_kw": 1.0},
            {"id": "B", "max_power_kw": 2.0},
        ],
    }

    plan = schedule_equal_share(snapshot)

    assert plan == {"A": 1.0, "B": 2.0}
    assert sum(plan.values()) == 3.0