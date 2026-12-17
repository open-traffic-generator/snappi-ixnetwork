"""Unit test for PFC receive-counter group selection (PR #719).

Validates snappi_ixnetwork.vport.Vport._pfc_groups_for_port -- the method that
decides which PFC priority groups appear in the port metrics. Per the OTG
model, a priority group is "in effect" only when at least one *enabled*
priority (layer1.flow_control.ieee_802_1qbb.enabled_pfc_priorities, default all
eight) is assigned to it via pfc_class_N (default group N). A disabled priority
is not part of any group regardless of its pfc_class_N.

This is a pure unit test: it builds a snappi config and calls the method
directly, with no IxNetwork session and no traffic.
"""

import snappi
from snappi_ixnetwork.vport import Vport


class _StubApi:
    """Minimal stand-in exposing only the snappi_config that
    _pfc_groups_for_port reads."""

    def __init__(self, config):
        self.snappi_config = config


def _vport_for(config):
    vport = Vport.__new__(Vport)
    vport._api = _StubApi(config)
    return vport


def _pfc_config(enabled=None, pfc=True):
    """Two-port config; enable IEEE 802.1Qbb PFC on both ports and, when
    ``enabled`` is given, set enabled_pfc_priorities to it."""
    config = snappi.api().config()
    config.ports.port(name="tx").port(name="rx")
    for name in ("tx", "rx"):
        l1 = config.layer1.layer1(name="%s_l1" % name, port_names=[name])[-1]
        if not pfc:
            continue
        l1.flow_control.choice = l1.flow_control.IEEE_802_1QBB
        qbb = l1.flow_control.ieee_802_1qbb
        if enabled is not None:
            qbb.enabled_pfc_priorities = list(enabled)
    return config


def test_pfc_groups_default_all_priorities():
    """Default enabled_pfc_priorities -> all eight groups in effect."""
    vport = _vport_for(_pfc_config())
    assert vport._pfc_groups_for_port("tx") == list(range(8))


def test_pfc_groups_only_enabled_priorities():
    """enabled_pfc_priorities = [3, 4] -> only groups 3 and 4 in effect."""
    vport = _vport_for(_pfc_config(enabled=[3, 4]))
    assert vport._pfc_groups_for_port("tx") == [3, 4]


def test_pfc_groups_none_enabled():
    """enabled_pfc_priorities = [] -> no priority belongs to any group."""
    vport = _vport_for(_pfc_config(enabled=[]))
    assert vport._pfc_groups_for_port("tx") == []


def test_pfc_groups_empty_without_pfc():
    """A port not configured for IEEE 802.1Qbb PFC reports no groups."""
    vport = _vport_for(_pfc_config(pfc=False))
    assert vport._pfc_groups_for_port("tx") == []
