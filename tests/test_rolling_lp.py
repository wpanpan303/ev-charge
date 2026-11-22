import cvxpy as cp

from src.algorithms.edf import schedule_edf
from src.algorithms.rolling_lp import schedule_rolling_lp


def test_empty_vehicles_returns_empty_plan():
    snapshot = {
        "capacity_kw": 10.0,
        "vehicles": [],
    }

    assert schedule_rolling_lp(snapshot) == {}


def test_zero_capacity_allocates_zero_power():
    snapshot = {
        "capacity_kw": 0.0,
        "vehicles": [
            {
                "id": "A",
                "remaining_kwh": 4.0,
                "max_power_kw": 6.0,
                "departure_time": "2026-11-17T10:00:00Z",
                "steps_left": 12,
            },
        ],
    }

    plan = schedule_rolling_lp(snapshot)

    assert plan == {"A": 0.0}


def test_vehicle_and_site_power_limits_are_respected():
    snapshot = {
        "capacity_kw": 10.0,
        "vehicles": [
            {
                "id": "A",
                "remaining_kwh": 8.0,
                "max_power_kw": 3.0,
                "departure_time": "2026-11-17T10:00:00Z",
                "steps_left": 12,
            },
            {
                "id": "B",
                "remaining_kwh": 8.0,
                "max_power_kw": 8.0,
                "departure_time": "2026-11-17T11:00:00Z",
                "steps_left": 12,
            },
        ],
    }

    plan = schedule_rolling_lp(snapshot)

    assert plan["A"] <= 3.0
    assert plan["B"] <= 8.0
    assert sum(plan.values()) <= 10.0


def test_vehicle_with_zero_remaining_energy_receives_zero_power():
    snapshot = {
        "capacity_kw": 10.0,
        "vehicles": [
            {
                "id": "completed",
                "remaining_kwh": 0.0,
                "max_power_kw": 6.0,
                "departure_time": "2026-11-17T10:00:00Z",
                "steps_left": 12,
            },
        ],
    }

    plan = schedule_rolling_lp(snapshot)

    assert plan == {"completed": 0.0}


def test_horizon_covers_later_vehicle_deadline():
    snapshot = {
        "capacity_kw": 6.0,
        "vehicles": [
            {
                "id": "A",
                "remaining_kwh": 6.0,
                "max_power_kw": 6.0,
                "departure_time": "2026-11-17T10:00:00Z",
                "steps_left": 12,
            },
            {
                "id": "B",
                "remaining_kwh": 6.0,
                "max_power_kw": 6.0,
                "departure_time": "2026-11-17T11:00:00Z",
                "steps_left": 24,
            },
        ],
    }

    plan = schedule_rolling_lp(snapshot)

    assert plan["A"] >= 5.99
    assert plan["B"] <= 0.01


def test_solver_failure_falls_back_to_edf(monkeypatch):
    snapshot = {
        "capacity_kw": 10.0,
        "vehicles": [
            {
                "id": "A",
                "remaining_kwh": 4.0,
                "max_power_kw": 6.0,
                "departure_time": "2026-11-17T10:00:00Z",
                "steps_left": 12,
            },
            {
                "id": "B",
                "remaining_kwh": 8.0,
                "max_power_kw": 6.0,
                "departure_time": "2026-11-17T11:00:00Z",
                "steps_left": 12,
            },
        ],
    }

    def raise_solver_error(*args, **kwargs):
        raise cp.error.SolverError("forced test failure")

    monkeypatch.setattr(
        cp.Problem,
        "solve",
        raise_solver_error,
    )

    plan = schedule_rolling_lp(snapshot)
    expected_plan = schedule_edf(snapshot)

    assert plan == expected_plan
