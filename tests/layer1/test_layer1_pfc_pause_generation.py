import pytest


@pytest.mark.skip(
    reason="Requires a card supporting PFC pause generation "
    "(e.g. AresONE-400G / Star400G); not available on Novus"
)
def test_layer1_pfc_pause_generation(api, utils):
    """
    Test that layer1 pfc_pause_generation settings are applied.

    Validation: read the pfcPauseGeneration node back using Restpy
    """
    config = api.config()
    tx_port = config.ports.add(
        name="Tx port", location=utils.settings.ports[0]
    )
    rx_port = config.ports.add(
        name="Rx port", location=utils.settings.ports[1]
    )
    l1 = config.layer1.add(name="l1", port_names=[rx_port.name])
    l1.speed = utils.settings.speed
    l1.auto_negotiate = True
    pfc = l1.pfc_pause_generation
    pfc.source_address = "00:11:22:33:44:55"
    pfc.high_threshold = 80
    pfc.low_threshold = 20
    p3 = pfc.priorities.add(priority=3)
    p3.classifier.dscp.values = [24, 25, 26, 30]
    p3.consumption_rate = 60
    p3.buffer_size = 1024
    p4 = pfc.priorities.add(priority=4)
    p4.classifier.dscp.values = [32]
    assert tx_port.name != rx_port.name
    api.set_config(config)

    vport = api._ixnetwork.Vport.find(Name=rx_port.name)
    l1_type = vport.Type.replace("Fcoe", "")
    node = getattr(vport.L1Config, l1_type[0].upper() + l1_type[1:])
    gen = node.PfcPauseGeneration
    assert gen.EnablePFCPause is True
    assert gen.HighThreshold == 80
    assert gen.LowThreshold == 20
    assert gen.SrcAddress.lower() == "00:11:22:33:44:55"
    by_priority = {p.PfcPriority: p for p in gen.Priority.find()}
    assert by_priority[3].EnablePFCPriority is True
    assert by_priority[3].DscpMapping == "24-26,30"
    assert by_priority[3].ConsumptionRate == 60
    assert by_priority[3].BufferSize == 1024
    assert by_priority[4].DscpMapping == "32"
    assert by_priority[0].EnablePFCPriority is False
