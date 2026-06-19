from localinfrabench.compose import (
    device_host_endpoints,
    needs_mqtt_broker,
    render_compose,
)
from localinfrabench.loader import discover_scenarios, resolve_scenario


def test_all_bundled_scenarios_load():
    catalog = discover_scenarios()
    assert set(catalog) >= {
        "solo-laptop",
        "personal-devices",
        "studio-smart-home",
        "family-home",
        "smart-home-pro",
    }


def test_resolve_by_id_and_dirname():
    by_id = resolve_scenario("family-home")
    by_dir = resolve_scenario("04-family-home")
    assert by_id.id == by_dir.id == "family-home"


def test_compose_renders_one_service_per_device_plus_mqtt():
    sc = resolve_scenario("studio-smart-home")
    compose = render_compose(sc)
    # one service per device, plus the shared MQTT broker (IoT scenario)
    assert needs_mqtt_broker(sc)
    assert "mqtt" in compose["services"]
    for d in sc.devices:
        assert d.id in compose["services"]
    assert len(compose["services"]) == len(sc.devices) + 1


def test_host_endpoints_unique():
    sc = resolve_scenario("family-home")
    endpoints = device_host_endpoints(sc)
    assert len(set(endpoints.values())) == len(sc.devices)


def test_compose_has_no_mqtt_when_no_iot():
    sc = resolve_scenario("personal-devices")
    assert not needs_mqtt_broker(sc)
    assert "mqtt" not in render_compose(sc)["services"]
