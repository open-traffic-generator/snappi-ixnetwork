"""Config-validation unit test for the PFC receive-counter feature (PR #719).

The PFC stats feature reports per-priority-group receive counters based on the
PFC priority -> group mapping configured on layer1
(flow_control.ieee_802_1qbb.pfc_class_N). This unit test validates that that
mapping -- the config the stats feature depends on -- is applied to IxNetwork
correctly, using the same layer1 config as the end-to-end test
(tests/pfc/test_pfc_stats_b2b.py): priorities 3 and 4 mapped lossless, the
rest left unset.

No traffic is run; the pushed layer1 config is read back via RestPy.

Note: an unset pfc_class_N resolves to its default (priority N -> group N), so
this config yields the full 1:1 priority->group mapping ([0..7]) on IxNetwork
-- i.e. all 8 priority groups are configured, which is why the stats feature
reports counters for all 8 groups.
"""


def test_pfc_stats_config(api, utils):
    """
    Setup (back-to-back),
    - both ports use IEEE 802.1Qbb (PFC) flow control
    - pfc_class_3 = 3 and pfc_class_4 = 4 (priorities 3, 4 lossless); every
      other pfc_class_N is left unset

    Validate (via RestPy, no traffic),
    - each port's PfcPriorityGroups == [0, 1, 2, 3, 4, 5, 6, 7]
      (each priority mapped to its own group; see module note)
    """
    lossless_priorities = [3, 4]
    # unset pfc_class_N defaults to group N, so the effective mapping is 1:1.
    expected_groups = list(range(8))

    config = api.config()
    tx, rx = config.ports.port(
        name="tx", location=utils.settings.ports[0]
    ).port(name="rx", location=utils.settings.ports[1])

    for port in (tx, rx):
        l1 = config.layer1.layer1(
            name="%s_l1" % port.name,
            port_names=[port.name],
            speed=utils.settings.speed,
            media=utils.settings.media,
        )[-1]
        l1.flow_control.choice = l1.flow_control.IEEE_802_1QBB
        qbb = l1.flow_control.ieee_802_1qbb
        for i in range(8):
            setattr(
                qbb,
                "pfc_class_%d" % i,
                i if i in lossless_priorities else None,
            )
    config.options.port_options.location_preemption = True

    api.set_config(config)

    validate_pfc_priority_groups(api, expected_groups)


def validate_pfc_priority_groups(api, expected_groups):
    """Read the PFC priority->group mapping back from IxNetwork and assert it
    matches the expected per-priority group assignment."""
    ixnetwork = api._ixnetwork
    vports = ixnetwork.Vport.find()
    assert len(vports) == 2, "expected 2 vports, found %d" % len(vports)
    for vport in vports:
        l1type = vport.Type.replace("Fcoe", "")
        l1type = l1type[0].upper() + l1type[1:]
        fcoe = getattr(vport.L1Config, l1type).Fcoe
        assert list(fcoe.PfcPriorityGroups) == expected_groups, (
            "port %s PfcPriorityGroups %s != expected %s"
            % (vport.Name, list(fcoe.PfcPriorityGroups), expected_groups)
        )
