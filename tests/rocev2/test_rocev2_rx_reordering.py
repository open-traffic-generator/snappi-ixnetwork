import time

import pytest
import snappi

from snappi_ixnetwork.device.rocev2 import RoCEv2
from snappi_ixnetwork.exceptions import SnappiIxnException


def _per_port_reordering_config(*values):
    config = snappi.Api().config()
    for i, value in enumerate(values):
        per_port_option = config.options.per_port_options.add()
        per_port_option.port_name = "p%d" % i
        per_port_option.protocols.add().rocev2.enable_rx_reordering = value
    return config


def test_rocev2_rx_reordering_mismatch_rejected():
    with pytest.raises(SnappiIxnException) as excinfo:
        RoCEv2.validate_config(_per_port_reordering_config(True, False))
    assert excinfo.value.status_code == 400
    assert "global" in str(excinfo.value.args)


@pytest.mark.parametrize("value", [True, False])
def test_rocev2_rx_reordering_same_value(value):
    config = _per_port_reordering_config(value, value)
    RoCEv2.validate_config(config)
    assert RoCEv2.rx_reordering(config.options) is value


@pytest.mark.skip(
    reason="""
    "Skipping this test in CI due to setup unavailability"
    """
)
@pytest.mark.parametrize("enable_rx_reordering", [False, True])
def test_rocev2_rx_reordering(api, utils, enable_rx_reordering):
    """
    Validate per_port_options.protocols.rocev2.enable_rx_reordering maps to
    /traffic/roceV2Traffic/roceV2TestConfig supportReordering
    """
    # configure rocev2
    config = _rocev2_config(api, utils, enable_rx_reordering)
    api.set_config(config)

    # start protocols
    cs = api.control_state()
    cs.protocol.all.state = cs.protocol.all.START
    api.set_control_state(cs)

    # start traffic: creates rocev2 traffic, sets supportReordering,
    # applies and starts transmit
    cs = api.control_state()
    cs.traffic.flow_transmit.state = cs.traffic.flow_transmit.START
    api.set_control_state(cs)

    test_config = (
        api._ixnetwork.Traffic.RoceV2Traffic.find().RoceV2TestConfig.find()
    )
    assert test_config.SupportReordering is enable_rx_reordering

    time.sleep(10)

    # stop traffic
    cs = api.control_state()
    cs.traffic.flow_transmit.state = cs.traffic.flow_transmit.STOP
    api.set_control_state(cs)

    # check stats
    req = api.metrics_request()
    req.rocev2_flow.per_qp.column_names = []
    qp_metrics = api.get_metrics(req).rocev2_flow_per_qp_metrics
    print(qp_metrics)
    assert len(qp_metrics) > 0
    assert sum(m.data_frames_tx for m in qp_metrics) > 0

    # stop protocols
    cs = api.control_state()
    cs.protocol.all.state = cs.protocol.all.STOP
    api.set_control_state(cs)


def _rocev2_config(api, utils, enable_rx_reordering):
    config = api.config()
    p1 = config.ports.add(name="tx", location=utils.settings.ports[0])
    p2 = config.ports.add(name="rx", location=utils.settings.ports[1])

    d1, d2 = config.devices.device(name="rocev2_1").device(name="rocev2_2")
    eth1, eth2 = d1.ethernets.add(), d2.ethernets.add()
    eth1.connection.port_name, eth2.connection.port_name = p1.name, p2.name
    eth1.mac, eth2.mac = "00:00:00:00:00:11", "00:00:00:00:00:22"
    eth1.name, eth2.name = "eth1", "eth2"
    ip1, ip2 = eth1.ipv4_addresses.add(), eth2.ipv4_addresses.add()
    ip1.name, ip2.name = "ip1", "ip2"
    ip1.address, ip2.address = "10.1.1.1", "10.1.1.2"
    ip1.prefix = ip2.prefix = 24
    ip1.gateway, ip2.gateway = ip2.address, ip1.address

    qps = []
    for dev, ip, dst, qp_name, qp_num in (
        (d1, ip1, ip2.address, "QP_1", 33),
        (d2, ip2, ip1.address, "QP_2", 34),
    ):
        intf = dev.rocev2.ipv4_interfaces.add()
        intf.ipv4_name = ip.name
        peer = intf.peers.add()
        peer.name = "RoCEv2 %s" % dev.name
        peer.destination_ip_address = dst
        qp = peer.qps.add()
        qp.qp_name = qp_name
        qp.connection_type.choice = "reliable_connection"
        qp.connection_type.reliable_connection.source_qp_number = qp_num
        qps.append(qp)

    rocev2_flow = config.stateful_flows.rocev2.add()
    for port, qp, flow_name in (("tx", qps[0], "QP_2"), ("rx", qps[1], "QP_1")):
        tx_port = rocev2_flow.tx_ports.add()
        tx_port.port_name = port
        tx_port.transmit_type.choice = "target_line_rate"
        tx_port.transmit_type.target_line_rate.value = 50
        flow = tx_port.transmit_type.target_line_rate.flows.add()
        flow.tx_endpoint = qp.qp_name
        flow.name = flow_name
        flow.rocev2_verb.choice = "send"

        per_port_option = config.options.per_port_options.add()
        per_port_option.port_name = port
        protocol = per_port_option.protocols.add()
        protocol.choice = "rocev2"
        protocol.rocev2.cnp.choice = "ip_dscp"
        protocol.rocev2.cnp.ip_dscp.value = 44
        protocol.rocev2.enable_rx_reordering = enable_rx_reordering
    return config
