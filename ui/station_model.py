"""Build a schematic Bullet world for the published charging sessions."""

from functools import lru_cache

from ui.a_components import STATES, vehicle_rows

STATION_BAY_COUNT = 20


def station_vehicles(report, snapshot, aliases):
    source = report or snapshot
    records = source.get("vehicles", [])
    executed = {row["vehicle"]: row for row in vehicle_rows(report, aliases=aliases)} if report else {}
    rows = []
    for record in records:
        state = record["state"]
        if state == "DISCONNECTED":
            continue
        alias = aliases[record["session_id"]]
        row = executed.get(alias, {
            "vehicle": alias, "target_energy_kwh": record["target_energy_kwh"],
            "delivered_energy_kwh": None, "actual_power_kw": None,
            "target_completion_percent": None,
        })
        rows.append({**row, "state": STATES[state], "status": state, "max_power_kw": record.get("max_power_kw"),
                     "departure": record.get("requested_departure_utc")})
    return sorted(rows, key=lambda row: int(row["vehicle"][7:]))


def allocate_bays(previous, aliases):
    """Keep occupied bays fixed and reuse the lowest vacant bay for each arrival."""
    bays = {alias: previous[alias] for alias in aliases
            if alias in previous and 0 <= previous[alias] < STATION_BAY_COUNT}
    occupied = set(bays.values())
    vacant = (index for index in range(STATION_BAY_COUNT) if index not in occupied)
    arrivals = (alias for alias in aliases if alias not in bays)
    bays.update(zip(arrivals, vacant))
    return bays


@lru_cache(maxsize=1)
def station_model():
    """Export box geometry and vehicle poses from a short-lived DIRECT world."""
    import pybullet as bullet

    columns = STATION_BAY_COUNT // 2
    half_width = columns * 1.45 + 1.9
    client = bullet.connect(bullet.DIRECT)
    if client < 0:
        raise RuntimeError("PyBullet DIRECT 连接失败")
    try:
        def box(position, size, color, solid=False):
            half_extents = tuple(value / 2 for value in size)
            rgba = tuple(int(color[index:index + 2], 16) / 255 for index in (0, 2, 4)) + (1,)
            visual = bullet.createVisualShape(bullet.GEOM_BOX, halfExtents=half_extents,
                                              rgbaColor=rgba, physicsClientId=client)
            collision = -1
            if solid:
                collision = bullet.createCollisionShape(bullet.GEOM_BOX, halfExtents=half_extents,
                                                        physicsClientId=client)
            body = bullet.createMultiBody(baseMass=0, baseCollisionShapeIndex=collision,
                                          baseVisualShapeIndex=visual, basePosition=position,
                                          physicsClientId=client)
            center, _ = bullet.getBasePositionAndOrientation(body, physicsClientId=client)
            shape = bullet.getVisualShapeData(body, physicsClientId=client)[0]
            return [*center, *shape[3], *[round(channel * 255) for channel in shape[7][:3]]]

        boxes = [
            box((0, 0, -.39), (half_width * 2 + 1.2, 19.2, .62), "263e51", solid=True),
            box((0, 0, -.07), (half_width * 2, 17.8, .14), "627587"),
            box((0, 0, .008), (half_width * 2, 4.35, .016), "435a6b"),
            box((0, 8.45, .09), (half_width * 2, .69, .18), "9db9c2"),
            box((0, -8.45, .09), (half_width * 2, .69, .18), "9db9c2"),
            box((-half_width + .75, 6.95, .82), (1.25, 1.8, 1.64), "cbdce0", solid=True),
            box((-half_width + .75, 6.95, 1.69), (1.48, 2.04, .14), "214459"),
            box((-half_width + .75, 5.99, .96), (.6, .12, .87), "4f788a"),
        ]
        for column in range(columns):
            x = (column - (columns - 1) / 2) * 2.9
            boxes.append(box((x, 0, .022), (1.45, .085, .018), "c8d6d8"))

        bays = []
        for index in range(STATION_BAY_COUNT):
            side = 1 if index % 2 == 0 else -1
            # Fill the central bays first so the first arrivals stay in focus.
            col = index // 2
            x = (-(col + 1) // 2 if col % 2 else col // 2) * 2.9 + 1.45
            y = side * 4.85
            boxes.extend([
                box((x, y, .022), (2.67, 4.8, .018), "516b7d"),
                box((x - 1.33, y, .035), (.065, 4.86, .018), "c8d6d8"),
                box((x + 1.33, y, .035), (.065, 4.86, .018), "c8d6d8"),
                box((x, side * 7.30, .035), (2.68, .065, .018), "c8d6d8"),
                box((x, side * 7.85, .11), (.92, .56, .22), "2c485b"),
                box((x, side * 7.85, .67), (.60, .38, 1.0), "e3eff0", solid=True),
                box((x, side * 7.61, .90), (.35, .15, .28), "276278"),
            ])
            parked, _ = bullet.multiplyTransforms((x, side * 7.85, 0), (0, 0, 0, 1),
                                                  (0, y - side * 7.85, 0), (0, 0, 0, 1))
            bays.append([parked[0], parked[1], side])

        car = [
            box((0, 0, .43), (1.66, 3.76, .54), "44bcb2", solid=True),
            box((0, -.14, .82), (1.42, 1.94, .34), "203d52"),
            box((0, -.16, 1.02), (1.29, 1.18, .13), "44bcb2"),
        ]
        for x in (-.76, .76):
            for y in (-1.21, 1.18):
                car.append(box((x, y, .28), (.27, .54, .50), "17293b"))
            car.append(box((x * .79, 1.89, .47), (.38, .09, .13), "e0f5fa"))
            car.append(box((x * .79, -1.89, .46), (.38, .09, .13), "fb8d80"))
        return {"boxes": boxes, "bays": bays, "car": car, "width": half_width * 2 + 1.2}
    finally:
        bullet.disconnect(client)
