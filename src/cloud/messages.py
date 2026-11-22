"""C wire validation, using A's public DTOs for snapshots and plans."""
import json
import math
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from src.common.schemas import PublicSnapshot, PublicVehicle, utc_time

ID = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")]


def valid_opaque_id(value):
    if not value.strip() or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("Session or station identifiers must be nonempty and contain no control characters")
    return value


# Official ACN session IDs contain an internal space before the timestamp.
# They are opaque public identifiers, separate from run IDs used in file paths.
SessionID = Annotated[str, Field(min_length=1, max_length=512), AfterValidator(valid_opaque_id)]
RunID = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")]
Seq = Annotated[int, Field(gt=0)]
Power = Annotated[float, Field(ge=0, allow_inf_nan=False)]


def valid_time(value):
    utc_time(value)
    return value


UTCText = Annotated[str, AfterValidator(valid_time)]


def unpack(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSON field")
            result[key] = value
        return result

    payload = json.loads(raw, object_pairs_hook=unique)
    if not isinstance(payload, dict):
        raise ValueError("Expected a JSON object")
    return payload


class Wire(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal[1] = 1


class Execution(Wire):
    run_id: ID
    snapshot_seq: Seq
    execution_seq: Seq
    sim_time_utc: UTCText
    public_snapshot: dict
    command_id: ID | None
    site_power_kw: Power
    capacity_kw: Power
    vehicles: list[dict]

    @model_validator(mode="after")
    def validate_report(self):
        snapshot = PublicSnapshot.from_dict(self.public_snapshot)
        if (snapshot.run_id != self.run_id or snapshot.snapshot_seq != self.snapshot_seq
                or utc_time(snapshot.sim_time_utc) != utc_time(self.sim_time_utc)
                or snapshot.capacity_kw != self.capacity_kw):
            raise ValueError("Execution report and snapshot do not match")
        published = {v.session_id: v.to_dict() for v in snapshot.vehicles}
        ids = set()
        powers = []
        for raw in self.vehicles:
            values = dict(raw)
            power = values.pop("actual_power_kw", None)
            excess = values.pop("excess_delivered_kwh", None)
            for value in (power, excess):
                if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                    raise ValueError("Invalid actual power or excess energy")
            vehicle = PublicVehicle.from_dict(values)
            before = published.get(vehicle.session_id)
            if (before is None or vehicle.session_id in ids
                    or any(values[key] != before[key] for key in values if key != "state")
                    or power > vehicle.max_power_kw
                    or (power > 0 and vehicle.state != "CHARGING")):
                raise ValueError("Execution vehicle and snapshot do not match")
            ids.add(vehicle.session_id)
            powers.append(power)
        if ids != published.keys() or not math.isclose(math.fsum(powers), self.site_power_kw, abs_tol=1e-8):
            raise ValueError("Execution total or vehicle set does not match")
        return self


class Ack(Wire):
    run_id: ID
    command_id: ID
    snapshot_seq: Seq
    sim_time_utc: UTCText
    accepted: bool
    reason: str
    actual_power_kw: dict[SessionID, Power]


class ClosedSession(BaseModel):
    """只接收A设备已经发生的离站结算，不携带私有未来事件或历史策略电量。"""
    model_config = ConfigDict(extra="forbid", strict=True)
    session_id: SessionID
    station_id: SessionID
    target_energy_kwh: Power | None
    delivered_energy_kwh: Power
    actual_disconnect_observed_utc: UTCText
    state: Literal["DISCONNECTED"]


class Session(Wire):
    run_id: ID
    session_seq: Seq
    sim_time_utc: UTCText
    session: ClosedSession

    @model_validator(mode="after")
    def validate_observed_departure(self):
        if utc_time(self.session.actual_disconnect_observed_utc) > utc_time(self.sim_time_utc):
            raise ValueError("Session departure has not happened at telemetry time")
        return self


class Event(Wire):
    run_id: ID
    event_seq: Seq
    sim_time_utc: UTCText
    event_type: Literal["started", "paused", "resumed", "finished", "capacity", "mode"]
    mode: Literal["CLOUD", "FALLBACK", "RESYNC"] = "CLOUD"
    detail: str


class Heartbeat(Wire):
    role: Literal["edge", "cloud"]
    wall_time: UTCText
    run_id: ID | None = None


class ControlRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    request_id: ID
    run_id: RunID | None = None
    capacity_kw: Power | None = None
    duration_sim_seconds: Annotated[int, Field(ge=1, le=86400)] | None = None


class Control(ControlRequest):
    run_id: RunID
    schema_version: Literal[1] = 1
    action: Literal["start", "pause", "resume", "finish", "capacity", "cloud-link"]


class ControlAck(Wire):
    run_id: ID
    request_id: ID
    accepted: bool
    reason: str


def topics(config):
    base = config["mqtt"]["topics"]
    return dict(base, control=base["command"] + "/control", control_ack=base["ack"] + "/control",
                sync=base["ack"] + "/sync")
