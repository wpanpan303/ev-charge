INELIGIBLE_STATUSES = {
    "WAITING",
    "TARGET_MET",
    "DISCONNECTED",
}


def _is_eligible(vehicle):
    """
    判断车辆当前是否有资格参与调度。
    """
    status = str(
        vehicle.get("status", "CHARGING")
    ).upper()

    if status in INELIGIBLE_STATUSES:
        return False

    remaining_kwh = vehicle.get("remaining_kwh")

    if remaining_kwh is not None:
        if float(remaining_kwh) <= 0.0:
            return False

    max_power_kw = max(
        0.0,
        float(vehicle.get("max_power_kw", 6.0)),
    )

    return max_power_kw > 0.0


def _edf_sort_key(vehicle):
    """
    EDF固定排序规则：

    1. 申报离站时间越早越优先；
    2. 离站时间相同时，接入时间越早越优先；
    3. 两个时间都相同时，按session_id固定排序。
    """
    departure_time = (
        vehicle.get("departure_time")
        or "9999-12-31T23:59:59Z"
    )
    connection_time = (
        vehicle.get("connection_time")
        or "9999-12-31T23:59:59Z"
    )
    session_id = vehicle.get(
        "session_id",
        vehicle["id"],
    )

    return (
        str(departure_time),
        str(connection_time),
        str(session_id),
    )


def schedule_edf(snapshot):
    """
    最早截止时间优先调度。

    先为所有车辆建立零功率计划，再过滤当前无资格参与调度的车辆。
    对有效车辆按离站时间、接入时间和session_id排序，依次分配容量。
    """
    capacity = max(
        0.0,
        float(snapshot.get("capacity_kw", 0.0)),
    )
    vehicles = snapshot.get("vehicles", [])

    if not vehicles:
        return {}

    plan = {
        vehicle["id"]: 0.0
        for vehicle in vehicles
    }

    eligible_vehicles = [
        vehicle
        for vehicle in vehicles
        if _is_eligible(vehicle)
    ]

    sorted_vehicles = sorted(
        eligible_vehicles,
        key=_edf_sort_key,
    )

    remaining_capacity = capacity

    for vehicle in sorted_vehicles:
        if remaining_capacity <= 0.0:
            break

        vehicle_id = vehicle["id"]
        max_power_kw = max(
            0.0,
            float(vehicle.get("max_power_kw", 6.0)),
        )

        allocated_power = min(
            max_power_kw,
            remaining_capacity,
        )

        plan[vehicle_id] = round(
            allocated_power,
            6,
        )
        remaining_capacity -= allocated_power

    return plan


def schedule(snapshot):
    """C 云端调用约定：``src.algorithms.edf.schedule(PublicSnapshot)`` → {session_id: kW}。

    与 ``schedule_edf`` 的唯一区别是入参：这里接受 PublicSnapshot（或白名单字典），
    内部先投影成策略视图。正式统一入口仍是 ``src.algorithms.schedule(name, snapshot)``。
    """
    from src.algorithms.adapter import as_strategy_view

    return schedule_edf(as_strategy_view(snapshot))
