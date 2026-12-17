import pytest

# needs back-to-back Ultra Ethernet capable ports, which CI does not have
pytestmark = pytest.mark.skip(
    reason="Skipping this test in CI due to setup unavailability"
)


def test_ue_minimal_config(api, ue_b2b_config, ue_ixn):
    """
    Minimal Ultra Ethernet config on both ports:
    - PHY with defaults
    - LLR enabled in both directions
    - CBFC sender and receiver with one lossless VC (PCP 3)
    Validate the settings land on /vport/ultraEthernet.
    """
    config = ue_b2b_config
    ue = config.ultra_ethernet.add(name="ue", port_names=["tx", "rx"])
    ue.llr.local_enable = True
    ue.llr.remote_enable = True
    for direction in (ue.cbfc.sender, ue.cbfc.receiver):
        vc = direction.virtual_channels.add()
        vc.lossless
        vc.mapping.vlan_pcp_dei.pcp_dei0 = [3]

    api.set_config(config)

    for port_name in ("tx", "rx"):
        ixn_ue = ue_ixn(port_name)
        assert ixn_ue.Phy.OCode == "0x6"
        assert ixn_ue.LinkLayerRetry.LocalEnable is True
        assert ixn_ue.LinkLayerRetry.RemoteEnable is True
        for ixn_direction in (ixn_ue.CbfcSender, ixn_ue.CbfcReceiver):
            assert ixn_direction.Enable is True
            assert ixn_direction.VcCount == 1
            vcs = ixn_direction.Vc.find()
            assert len(vcs) == 1
            assert vcs[0].VcMode == "lossLess"
            assert vcs[0].VcVlanPcpMappingDEI0 == "3"


def test_ue_validation(api, ue_b2b_config):
    """
    Invalid Ultra Ethernet configs are rejected with a 400 error
    """
    config = ue_b2b_config
    config.ultra_ethernet.add(name="ue1", port_names=["tx"])
    config.ultra_ethernet.add(name="ue2", port_names=["tx"])
    with pytest.raises(Exception) as err:
        api.set_config(config)
    assert err.value.args[0] == 400
    assert "port tx is used by ultra_ethernet ue1 and ue2" in str(err.value)

    config.ultra_ethernet.clear()
    ue = config.ultra_ethernet.add(name="ue", port_names=["tx", "rx"])
    sender = ue.cbfc.sender
    sender.credit_size = 100
    for _ in range(5):
        vc = sender.virtual_channels.add()
        vc.lossless
    with pytest.raises(Exception) as err:
        api.set_config(config)
    assert err.value.args[0] == 400
    assert "credit_size 100" in str(err.value)
    assert "at most 4 lossless VCs" in str(err.value)


if __name__ == "__main__":
    pytest.main(["-s", __file__])
