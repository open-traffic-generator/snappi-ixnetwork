"""Unit tests for layer1.pfc_pause_generation (no hardware required)."""

import pytest
import snappi

from snappi_ixnetwork.validation import Validation
from snappi_ixnetwork.vport import Vport

XPATH = "/vport[1]/l1Config/starFourHundredGigLan/pfcPauseGeneration"


def make_layer1(priorities=((3, [24, 25, 26]),), **kwargs):
    config = snappi.Api().config()
    layer1 = config.layer1.add(name="l1", port_names=["p1"])
    pfc = layer1.pfc_pause_generation
    for key, value in kwargs.items():
        setattr(pfc, key, value)
    for priority, dscp_values in priorities:
        entry = pfc.priorities.add(priority=priority)
        entry.classifier.dscp.values = dscp_values
    return config, layer1


def vport(vport_type="starFourHundredGigLan"):
    return {"xpath": "/vport[1]", "type": vport_type, "name": "p1"}


def build(layer1, vport_type="starFourHundredGigLan"):
    imports = []
    Vport.__new__(Vport)._set_pfc_pause_generation(
        vport(vport_type), layer1, imports
    )
    return imports


@pytest.mark.parametrize(
    "values, expected",
    [
        ([], ""),
        ([5], "5"),
        ([0, 1, 2, 5], "0-2,5"),
        ([8, 7, 5, 0, 1, 2, 63], "0-2,5,7-8,63"),
        ([3, 3, 4], "3-4"),
    ],
)
def test_dscp_ranges(values, expected):
    assert Vport._dscp_ranges(values) == expected


def test_validation_accepts_valid_config():
    config, _ = make_layer1(priorities=((3, [1, 2]), (4, [3])))
    Validation.validate_pfc_pause_generation(config)


def test_validation_without_layer1_or_pfc():
    Validation.validate_pfc_pause_generation(snappi.Api().config())
    config = snappi.Api().config()
    config.layer1.add(name="l1", port_names=["p1"])
    Validation.validate_pfc_pause_generation(config)


@pytest.mark.parametrize(
    "kwargs, match",
    [
        (dict(high_threshold=10, low_threshold=10), "high_threshold"),
        (dict(high_threshold=20, low_threshold=30), "high_threshold"),
        (dict(low_threshold=95), "high_threshold"),  # default high is 90
        (
            dict(priorities=((3, [1]), (3, [2]))),
            "priority 3 appears more than once",
        ),
        (
            dict(priorities=((3, [1, 2]), (4, [2]))),
            "DSCP 2 is used by both priority 3 and priority 4",
        ),
    ],
)
def test_validation_rejects(kwargs, match):
    config, _ = make_layer1(**kwargs)
    with pytest.raises(ValueError, match=match):
        Validation.validate_pfc_pause_generation(config)


def test_import_defaults_and_priority_layout():
    _, layer1 = make_layer1()
    imports = build(layer1)
    assert len(imports) == 9
    assert imports[0] == {
        "xpath": XPATH,
        "enablePFCPause": True,
        "destAddress": "01:80:C2:00:00:01",
        "highThreshold": 90,
        "lowThreshold": 10,
    }
    by_xpath = {i["xpath"]: i for i in imports[1:]}
    assert sorted(by_xpath) == sorted(
        "%s/priority[%d]" % (XPATH, n) for n in range(1, 9)
    )
    enabled = [i for i in imports[1:] if i["enablePFCPriority"] is True]
    assert enabled == [
        {
            "xpath": XPATH + "/priority[4]",
            "enablePFCPriority": True,
            "consumptionRate": 50,
            "bufferSize": 2048,
            "dscpMapping": "24-26",
        }
    ]
    for item in imports[1:]:
        if item is not enabled[0]:
            assert item["enablePFCPriority"] is False


def test_import_explicit_values_and_source_address():
    _, layer1 = make_layer1(
        priorities=((0, [0]), (7, [56, 57, 63])),
        source_address="00:11:22:33:44:55",
        high_threshold=80,
        low_threshold=20,
    )
    pri = layer1.pfc_pause_generation.priorities
    pri[1].consumption_rate = 75
    pri[1].buffer_size = 4096
    imports = build(layer1)
    assert imports[0]["srcAddress"] == "00:11:22:33:44:55"
    assert imports[0]["highThreshold"] == 80
    assert imports[0]["lowThreshold"] == 20
    seven = imports[8]
    assert seven["xpath"] == XPATH + "/priority[8]"
    assert seven["consumptionRate"] == 75
    assert seven["bufferSize"] == 4096
    assert seven["dscpMapping"] == "56-57,63"
    assert imports[1]["dscpMapping"] == "0"


def test_import_strips_fcoe_suffix_from_type():
    _, layer1 = make_layer1()
    imports = build(layer1, "starFourHundredGigLanFcoe")
    assert imports[0]["xpath"] == XPATH


def test_unsupported_vport_type_rejected():
    _, layer1 = make_layer1()
    with pytest.raises(TypeError, match="not supported on port p1"):
        build(layer1, "novusHundredGigLan")


def test_absent_config_disables_on_supported_type():
    layer1 = snappi.Api().config().layer1.add(name="l1", port_names=["p1"])
    assert build(layer1) == [{"xpath": XPATH, "enablePFCPause": False}]


def test_absent_config_ignored_on_unsupported_type():
    layer1 = snappi.Api().config().layer1.add(name="l1", port_names=["p1"])
    assert build(layer1, "novusHundredGigLan") == []
