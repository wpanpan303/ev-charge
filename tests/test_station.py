from ui.station_model import allocate_bays, station_model


def test_station_has_twenty_distinct_parking_poses():
    bays = station_model()["bays"]
    assert len(bays) == 20
    assert len({tuple(bay) for bay in bays}) == 20


def test_arrivals_reuse_a_vacant_bay_without_expanding_the_station():
    vehicles = [f"vehicle{index:03d}" for index in range(1, 23)]
    first = allocate_bays({}, vehicles)
    assert list(first) == vehicles[:20]
    assert set(first.values()) == set(range(20))

    remaining = allocate_bays(first, vehicles[1:])
    assert len(remaining) == 20
    assert all(remaining[vehicle] == first[vehicle] for vehicle in vehicles[1:20])
    assert remaining[vehicles[20]] == first[vehicles[0]]
    assert vehicles[21] not in remaining
