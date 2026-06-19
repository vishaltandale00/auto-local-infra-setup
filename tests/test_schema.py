import pytest

from localinfrabench.schema import (
    Check,
    CheckType,
    Device,
    DeviceType,
    Goal,
    NetworkConditions,
    Scenario,
)


def _minimal_devices():
    return [
        Device(id="laptop", name="Laptop", type=DeviceType.laptop),
        Device(id="nas", name="NAS", type=DeviceType.nas),
    ]


def test_valid_scenario():
    sc = Scenario(
        id="t",
        title="t",
        summary="s",
        devices=_minimal_devices(),
        goals=[Goal(id="g", description="d")],
    )
    assert sc.device("laptop").type is DeviceType.laptop
    assert sc.id == "t"


def test_duplicate_device_ids_rejected():
    with pytest.raises(ValueError):
        Scenario(
            id="t",
            title="t",
            summary="s",
            devices=[
                Device(id="dup", name="a", type=DeviceType.laptop),
                Device(id="dup", name="b", type=DeviceType.phone),
            ],
            goals=[Goal(id="g", description="d")],
        )


def test_partition_references_must_exist():
    with pytest.raises(ValueError):
        Scenario(
            id="t",
            title="t",
            summary="s",
            devices=_minimal_devices(),
            network=NetworkConditions(partitions=[["ghost"]]),
            goals=[Goal(id="g", description="d")],
        )


def test_check_device_reference_validated():
    with pytest.raises(ValueError):
        Scenario(
            id="t",
            title="t",
            summary="s",
            devices=_minimal_devices(),
            goals=[Goal(id="g", description="d")],
            checks=[
                Check(
                    id="c",
                    type=CheckType.data_backed_up,
                    description="d",
                    params={"source": "laptop", "target": "ghost"},
                )
            ],
        )


def test_bad_device_id_pattern_rejected():
    with pytest.raises(ValueError):
        Device(id="Bad ID", name="x", type=DeviceType.laptop)
