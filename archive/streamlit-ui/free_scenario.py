"""Session-local simulator for user-created charging sessions."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from math import ceil, fsum
from uuid import uuid4

from src.algorithms import schedule
from src.common.schemas import PublicSnapshot, PublicVehicle
from src.edge.device import completion_delay_seconds, integrate_energy
from ui.station_model import STATION_BAY_COUNT


STEP_SECONDS = 60
STRATEGIES = {"equal_share": "均分", "edf": "最早离站优先", "rolling_lp": "滚动 LP"}


@dataclass
class ScenarioVehicle:
    name: str
    arrival: datetime
    departure: datetime
    target: float
    limit: float
    delivered: float = 0.0
    bay: int | None = None
    connected_at: datetime | None = None
    left_at: datetime | None = None
    power: float = 0.0

    def state(self, now):
        if self.left_at is not None:
            return "已离站"
        if self.bay is None:
            return "等待到达" if self.arrival > now else "场外排队"
        if self.delivered >= self.target:
            return "目标已达成"
        return "正在充电" if self.power > 0 else "在位等待供电"


class FreeScenario:
    def __init__(self, now, capacity, efficiency=1.0):
        self.id = uuid4().hex
        self.now = now
        self.capacity = capacity
        self.efficiency = efficiency
        self.strategy = "equal_share"
        self.vehicles: list[ScenarioVehicle] = []
        self.sequence = 0

    def add(self, arrival_minutes, stay_minutes, target, limit):
        arrival = self.now + timedelta(minutes=arrival_minutes)
        vehicle = ScenarioVehicle(f"vehicle{len(self.vehicles) + 1:03d}", arrival,
                                  arrival + timedelta(minutes=stay_minutes), target, limit)
        self.vehicles.append(vehicle)
        self._replan()
        return vehicle

    def leave(self, vehicle):
        if vehicle.arrival <= self.now and vehicle.left_at is None:
            vehicle.left_at = self.now
            self._replan()

    def configure(self, capacity, strategy):
        self.capacity = capacity
        self.strategy = strategy
        self._replan()

    def _replan(self):
        for vehicle in self.vehicles:
            vehicle.power = 0.0
            if vehicle.left_at is None and vehicle.departure <= self.now:
                vehicle.left_at = vehicle.departure
            if vehicle.left_at is not None:
                vehicle.bay = None

        occupied = {vehicle.bay for vehicle in self.vehicles if vehicle.bay is not None}
        waiting = sorted((vehicle for vehicle in self.vehicles
                          if vehicle.bay is None and vehicle.left_at is None and vehicle.arrival <= self.now),
                         key=lambda vehicle: vehicle.arrival)
        vacant = (bay for bay in range(STATION_BAY_COUNT) if bay not in occupied)
        for vehicle, bay in zip(waiting, vacant):
            vehicle.bay = bay
            vehicle.connected_at = self.now

        connected = [vehicle for vehicle in self.vehicles if vehicle.bay is not None]
        self.sequence += 1
        if not connected or self.capacity == 0:
            return
        snapshot = PublicSnapshot(
            self.id, self.sequence, self.now.isoformat(), self.capacity, STEP_SECONDS,
            tuple(PublicVehicle(vehicle.name, str(vehicle.bay), vehicle.connected_at.isoformat(),
                                vehicle.target, vehicle.delivered, vehicle.departure.isoformat(),
                                vehicle.limit, "TARGET_MET" if vehicle.delivered >= vehicle.target else "QUEUED")
                  for vehicle in connected),
        )
        plan = schedule(self.strategy, snapshot)
        allocated = []
        for vehicle in connected:
            remaining_capacity = max(0.0, self.capacity - fsum(allocated))
            if vehicle.delivered < vehicle.target:
                vehicle.power = min(vehicle.limit, remaining_capacity, max(0.0, plan.get(vehicle.name, 0.0)))
            allocated.append(vehicle.power)

    def advance(self):
        end = self.now + timedelta(seconds=STEP_SECONDS)
        while self.now < end:
            boundary = end
            for vehicle in self.vehicles:
                if vehicle.left_at is not None:
                    continue
                if self.now < vehicle.arrival < boundary:
                    boundary = vehicle.arrival
                if self.now < vehicle.departure < boundary:
                    boundary = vehicle.departure
                if vehicle.power > 0:
                    delay = completion_delay_seconds(vehicle.target - vehicle.delivered, vehicle.power, self.efficiency)
                    if delay < (boundary - self.now).total_seconds():
                        boundary = min(boundary, self.now + timedelta(microseconds=max(1, ceil(delay * 1e6))))
            elapsed = (boundary - self.now).total_seconds()
            for vehicle in self.vehicles:
                if vehicle.power > 0:
                    result = integrate_energy(vehicle.power, elapsed, vehicle.target - vehicle.delivered, self.efficiency)
                    vehicle.delivered = vehicle.target if result.target_met else vehicle.delivered + result.delta_kwh
            self.now = boundary
            self._replan()
