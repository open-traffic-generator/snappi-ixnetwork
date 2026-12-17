"""Unit tests for the device compaction option (SNAP-51 / SNAP-75).

Two things are covered:

1. The public ``Api.enable_device_compaction()`` contract - default,
   setter and argument validation.
2. The ``Compactor`` behaviour that the option gates, including the fact
   that a Device Group with no twin keeps a scalar ``name`` and is never
   re-registered through ``set_scalable``. That is the state every Device
   Group lands in when compaction is disabled, which is why disabling it
   only needs the ``compact()`` calls to be skipped.
"""

import pytest

from snappi_ixnetwork.device.base import MultiValue
from snappi_ixnetwork.device.compactor import Compactor
from snappi_ixnetwork.exceptions import SnappiIxnException
from snappi_ixnetwork.snappi_api import Api


class StubObjectDb(object):
    """Records set_scalable calls in place of IxNetObjects."""

    def __init__(self):
        self.set_scalable_calls = []

    def set_scalable(self, ixnobject, strict_key_match=True):
        self.set_scalable_calls.append(ixnobject)


class StubApi(object):
    def __init__(self):
        self.ixn_objects = StubObjectDb()
        self.ixn_routes = StubObjectDb()


def make_device_group(name, mac, vlan_id):
    """Build a Device Group node shaped like the ones Ngpf produces.

    Per-device values (mac, mtu, vlanId) are MultiValue, which is what
    makes two otherwise identical devices compactable.
    """
    return {
        "xpath": "/topology[1]/deviceGroup[@name='%s']" % name,
        "name": name,
        "multiplier": 1,
        "ethernet": [
            {
                "xpath": "/topology[1]/deviceGroup[@name='%s']/ethernet[1]"
                % name,
                "name": "eth-%s" % name,
                "mac": MultiValue(mac),
                "mtu": MultiValue(1500),
                "vlan": [
                    {
                        "xpath": "/topology[1]/deviceGroup[@name='%s']"
                        "/ethernet[1]/vlan[1]" % name,
                        "name": "vlan-%s" % name,
                        "vlanId": MultiValue(vlan_id),
                    }
                ],
            }
        ],
    }


# ---------------------------------------------------------------------------
# Public API contract
# ---------------------------------------------------------------------------


def test_device_compaction_defaults_to_enabled():
    """Default must stay True so existing behaviour is unchanged."""
    assert Api()._device_compaction is True


def test_enable_device_compaction_toggles():
    api = Api()

    api.enable_device_compaction(False)
    assert api._device_compaction is False

    api.enable_device_compaction(True)
    assert api._device_compaction is True

    # Calling it with no argument re-enables compaction.
    api.enable_device_compaction(False)
    api.enable_device_compaction()
    assert api._device_compaction is True


@pytest.mark.parametrize("bad_value", ["false", "True", 0, 1, None, []])
def test_enable_device_compaction_rejects_non_bool(bad_value):
    """A truthy string such as "false" must not silently enable it."""
    api = Api()
    with pytest.raises(SnappiIxnException) as err:
        api.enable_device_compaction(bad_value)
    assert "expects a bool" in str(err.value)
    # The setting is left untouched by a rejected call.
    assert api._device_compaction is True


def test_device_and_port_compaction_are_independent():
    api = Api()

    api.enable_device_compaction(False)
    assert api._port_compaction is False

    api._enable_port_compaction(True)
    assert api._device_compaction is False
    assert api._port_compaction is True


# ---------------------------------------------------------------------------
# What the option gates
# ---------------------------------------------------------------------------


def test_compactor_merges_identical_device_groups():
    """Two same-shaped devices become one DG with multiplier 2.

    This is the behaviour Cisco objected to, and the default path we must
    not regress.
    """
    api = StubApi()
    dg1 = make_device_group("dev1", "00:10:00:00:00:01", 10)
    dg2 = make_device_group("dev2", "00:10:00:00:00:02", 20)
    roots = [dg1, dg2]

    Compactor(api).compact(roots)

    assert len(roots) == 1
    survivor = roots[0]
    assert survivor["multiplier"] == 2
    # Names are folded into a list, which is why the UI shows the merged
    # group under the first device's name.
    assert survivor["name"] == ["dev1", "dev2"]
    assert survivor["ethernet"][0]["mac"].value == [
        "00:10:00:00:00:01",
        "00:10:00:00:00:02",
    ]
    assert survivor["ethernet"][0]["vlan"][0]["vlanId"].value == [10, 20]
    assert api.ixn_objects.set_scalable_calls != []


def test_compactor_leaves_a_lone_device_group_untouched():
    """A DG with no twin keeps multiplier 1, a scalar name, and is never
    passed to set_scalable.

    Disabling compaction puts every DG in exactly this state, so skipping
    the compact() calls needs no compensating registration.
    """
    api = StubApi()
    dg = make_device_group("dev1", "00:10:00:00:00:01", 10)
    roots = [dg]

    Compactor(api).compact(roots)

    assert len(roots) == 1
    assert roots[0]["multiplier"] == 1
    assert roots[0]["name"] == "dev1"
    assert api.ixn_objects.set_scalable_calls == []
    assert api.ixn_routes.set_scalable_calls == []


def test_compactor_keeps_structurally_different_device_groups_apart():
    """Devices with different stacks are not merged even by default."""
    api = StubApi()
    dg1 = make_device_group("dev1", "00:10:00:00:00:01", 10)
    dg2 = make_device_group("dev2", "00:10:00:00:00:02", 20)
    del dg2["ethernet"][0]["vlan"]
    roots = [dg1, dg2]

    Compactor(api).compact(roots)

    assert len(roots) == 2
    assert roots[0]["name"] == "dev1"
    assert roots[1]["name"] == "dev2"
    assert api.ixn_objects.set_scalable_calls == []


if __name__ == "__main__":
    pytest.main(["-vv", "-s", __file__])
