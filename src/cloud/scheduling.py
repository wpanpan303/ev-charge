"""Convert B's scheduling output into A's shared PowerPlan."""
from datetime import timedelta
from math import fsum, nextafter
from time import perf_counter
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


class FormalScheduler:
    """B统一入口适配器；真实耗时/EDF降级原因留给云端记录，不混入PowerPlan白名单。"""

    def __init__(self, strategy):
        from src.algorithms import RESTRICTED_STRATEGIES, STRATEGIES, schedule
        if strategy not in RESTRICTED_STRATEGIES or not callable(STRATEGIES.get(strategy)):
            raise ValueError(f"B strategy {strategy} has not been supplied")
        self.strategy = strategy
        self._schedule = schedule
        self.last_metadata = None

    def __call__(self, snapshot):
        started = perf_counter()
        reasons = []
        metadata = {"strategy": self.strategy, "wall_time_ms": None, "solver_time_ms": None,
                    "used_fallback": False, "fallback_reasons": reasons,
                    "solver": "CLARABEL" if self.strategy == "rolling_lp" else None}
        try:
            options = {"on_fallback": reasons.append} if self.strategy == "rolling_lp" else {}
            powers = self._schedule(self.strategy, snapshot, **options)
            # B交付的三个策略返回会话功率字典；原始方法和统一入口均保持不变。
            return powers
        except Exception as exc:
            metadata["error_type"] = type(exc).__name__
            raise
        finally:
            metadata["wall_time_ms"] = (perf_counter() - started) * 1000
            metadata["used_fallback"] = bool(reasons)
            # B原生接口不暴露CVXPY solver_stats；不拿总调用时间伪造纯求解时间。
            self.last_metadata = metadata


def scheduler(strategy):
    if strategy in {"fixture_share", "fixture_edf", "fixture_asap"}:
        return lambda snapshot: fixture_powers(snapshot, strategy)
    if strategy not in {"equal_share", "edf", "rolling_lp"}:
        raise ValueError(f"Unknown strategy: {strategy}")
    return FormalScheduler(strategy)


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
