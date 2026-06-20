from localinfrabench.agent import build_context
from localinfrabench.compose import (
    bench_network_name,
    device_host_endpoints,
    device_internal_endpoints,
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


def test_bench_network_is_pinned_and_external_joinable():
    sc = resolve_scenario("family-home")
    name = bench_network_name(sc)
    net = render_compose(sc)["networks"]
    # the network's docker name is pinned (not project-prefixed) so an external
    # stack can join it
    assert any(cfg.get("name") == name for cfg in net.values())


def test_context_exposes_deploy_dir_and_internal_endpoints(tmp_path):
    sc = resolve_scenario("solo-laptop")
    ctx = build_context(sc, tmp_path)
    assert ctx.deploy_dir.is_dir()
    assert ctx.bench_network == bench_network_name(sc)
    internal = device_internal_endpoints(sc)
    for handle in ctx.devices:
        assert handle.internal_endpoint == internal[handle.id]
        assert handle.internal_endpoint.startswith("http://") and ":8080" in handle.internal_endpoint
