"""Convert B's scheduling output into A's shared PowerPlan."""
from datetime import timedelta
from importlib import import_module
from math import fsum, nextafter
from uuid import uuid4

from src.common.control import PowerPlan
from src.common.schemas import utc_time


def fixture_powers(snapshot, strategy):
    eligible = [v for v in snapshot.vehicles if v.target_energy_kwh is not None
                and v.delivered_energy_kwh < v.target_energy_kwh]
    if strategy == "fixture_asap":
        return {v.session_id: v.max_power_kw for v in eligible}
    if strategy == "fixture_edf":
        eligible.sort(key=lambda v: (utc_time(v.requested_departure_utc), utc_time(v.connection_time_utc), v.session_id))
    elif strategy == "fixture_share":
        eligible.sort(key=lambda v: (v.max_power_kw, v.session_id))
    else:
        raise ValueError(f"Unknown fixture policy: {strategy}")
    capacity = snapshot.capacity_kw
    powers = {}
    for index, vehicle in enumerate(eligible):
        remaining = max(0.0, capacity - fsum(powers.values()))
        share = remaining / (len(eligible) - index) if strategy == "fixture_share" else remaining
        powers[vehicle.session_id] = min(vehicle.max_power_kw, share)
    if fsum(powers.values()) > capacity:
        last = max(powers, key=powers.get)
        powers[last] = nextafter(powers[last], 0.0)
    return powers


def scheduler(strategy):
    if strategy in {"fixture_share", "fixture_edf", "fixture_asap"}:
        return lambda snapshot: fixture_powers(snapshot, strategy)
    if strategy not in {"equal_share", "edf", "rolling_lp"}:
        raise ValueError(f"Unknown strategy: {strategy}")
    schedule = getattr(import_module(f"src.algorithms.{strategy}"), "schedule", None)
    if not callable(schedule):
        raise ValueError(f"B strategy {strategy} has not been supplied")
    return schedule


def build_plan(snapshot, schedule, version=None, command_id=None):
    result = schedule(snapshot)
    if isinstance(result, PowerPlan):
        plan = result
    else:
        plan = PowerPlan(
            run_id=snapshot.run_id, command_id=command_id or uuid4().hex,
            snapshot_seq=snapshot.snapshot_seq, plan_version=version or snapshot.snapshot_seq,
            valid_from_sim=snapshot.sim_time_utc,
            expires_at_sim=(utc_time(snapshot.sim_time_utc)
                            + timedelta(seconds=snapshot.control_period_seconds)).isoformat(),
            power_kw=result,
        )
    if (plan.run_id != snapshot.run_id or plan.snapshot_seq != snapshot.snapshot_seq
            or not utc_time(plan.valid_from_sim) <= utc_time(snapshot.sim_time_utc) < utc_time(plan.expires_at_sim)
            or set(plan.power_kw) - {v.session_id for v in snapshot.vehicles}):
        raise ValueError("B plan does not match the current public snapshot")
    return plan
