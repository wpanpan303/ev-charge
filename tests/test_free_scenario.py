from datetime import datetime, timezone

from streamlit.testing.v1 import AppTest

from ui.free_scenario import FreeScenario


def test_full_station_reuses_bay_and_preserves_queue_order():
    scenario = FreeScenario(datetime(2026, 1, 1, tzinfo=timezone.utc), 40.0)
    vehicles = [scenario.add(0, 60, 10.0, 7.0) for _ in range(22)]
    assert [car.power for car in vehicles[:20]] == [2.0] * 20
    assert [car.state(scenario.now) for car in vehicles[20:]] == ["场外排队", "场外排队"]
    scenario.leave(vehicles[0])
    assert vehicles[20].bay == 0 and vehicles[20].power == 2.0
    assert vehicles[21].bay is None


def test_step_admits_scheduled_arrivals_and_stops_supply_at_departure():
    scenario = FreeScenario(datetime(2026, 1, 1, tzinfo=timezone.utc), 60.0)
    first = scenario.add(0, 1, 2.0, 60.0)
    second = scenario.add(1, 4, 0.5, 60.0)
    assert second.state(scenario.now) == "等待到达"
    scenario.advance()
    assert first.delivered == 1 and first.state(scenario.now) == "已离站"
    assert second.delivered == 0 and second.power == 60
    scenario.advance()
    assert first.delivered == 1
    assert second.delivered == 0.5 and second.power == 0


def test_page_add_step_and_apply_zero_capacity():
    app = AppTest.from_string(
        "from ui.free_scenario_view import render_free_scenario\n"
        "render_free_scenario({'capacity_kw': 60., 'max_vehicle_power_kw': 7., 'efficiency': 1.})"
    ).run()
    assert not app.exception
    assert app.metric[0].value == "0 / 20"
    next(button for button in app.button if button.label == "添加车辆").click().run()
    assert not app.exception
    assert app.metric[0].value == "1 / 20"
    app.button(key="free_step").click().run()
    assert not app.exception
    assert app.dataframe[0].value.iloc[0]["已交付（kWh）"] > 0
    next(field for field in app.number_input if field.label == "站点总容量（kW）").set_value(0.0)
    next(button for button in app.button if button.label == "应用设置").click().run()
    assert not app.exception
    assert app.metric[2].value == "0.000 / 0"
    app.selectbox(key="free_departure").set_value("vehicle001").run()
    app.button(key="free_leave").click().run()
    assert not app.exception
    assert app.metric[0].value == "0 / 20"
    assert app.dataframe[0].value.iloc[0]["状态"] == "已离站"
