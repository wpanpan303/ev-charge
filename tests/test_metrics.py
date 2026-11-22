import pytest

import src.experiments.metrics as metrics


def test_calculates_session_service_metrics():
    sessions = [
        {
            "session_id": "A",
            "target_kwh": 4.0,
            "delivered_kwh": 4.0,
        },
        {
            "session_id": "B",
            "target_kwh": 6.0,
            "delivered_kwh": 3.0,
        },
        {
            "session_id": "no-demand",
            "target_kwh": 0.0,
            "delivered_kwh": 0.0,
        },
    ]

    result = metrics.calculate_run_metrics(
        sessions=sessions,
        telemetry=[],
        solver_records=[],
    )

    assert result["eligible_session_count"] == 2
    assert result["total_target_kwh"] == 10.0
    assert result["total_delivered_kwh"] == 7.0
    assert result["served_kwh"] == 7.0
    assert result["total_unmet_kwh"] == 3.0
    assert result["p90_unmet_kwh"] == pytest.approx(2.7)
    assert result["satisfaction_percent"] == 70.0
    assert result["completion_percent"] == 50.0
    assert result["overdelivered_kwh"] == 0.0


def test_reports_overdelivery_without_inflating_satisfaction():
    sessions = [
        {
            "session_id": "A",
            "target_kwh": 2.0,
            "delivered_kwh": 3.0,
        },
    ]

    result = metrics.calculate_run_metrics(
        sessions=sessions,
        telemetry=[],
        solver_records=[],
    )

    assert result["total_delivered_kwh"] == 3.0
    assert result["served_kwh"] == 2.0
    assert result["total_unmet_kwh"] == 0.0
    assert result["overdelivered_kwh"] == 1.0
    assert result["satisfaction_percent"] == 100.0
    assert result["completion_percent"] == 100.0


def test_calculates_power_and_solver_metrics():
    telemetry = [
        {
            "duration_hours": 0.5,
            "total_power_kw": 8.0,
            "capacity_kw": 10.0,
        },
        {
            "duration_hours": 0.5,
            "total_power_kw": 12.0,
            "capacity_kw": 10.0,
        },
    ]

    solver_records = [
        {
            "solve_time_ms": 10.0,
            "status": "optimal",
            "fallback": False,
        },
        {
            "solve_time_ms": 30.0,
            "status": "failed",
            "fallback": True,
        },
    ]

    result = metrics.calculate_run_metrics(
        sessions=[],
        telemetry=telemetry,
        solver_records=solver_records,
    )

    assert result["peak_power_kw"] == 12.0
    assert result["limit_exceedance_hours"] == 0.5
    assert result["excess_energy_kwh"] == 1.0
    assert result["solver_time_p50_ms"] == 20.0
    assert result["solver_time_p95_ms"] == pytest.approx(
        29.0
    )
    assert result["solver_failure_count"] == 1
    assert result["fallback_count"] == 1