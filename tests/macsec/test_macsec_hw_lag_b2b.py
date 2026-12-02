"""Back-to-back hardware MACsec over a one port LAG on each side.

One test, written to check the first assumptions of docs/HW_MACSEC_LAG_PLAN.md
(section 8) on a chassis:

  port 1 -- lag1 (macsec) ========= lag2 (macsec) -- port 2

Each LAG has one member port and carries static key, inline crypto MACsec.
A device with an IPv4 address sits on each LAG and a flow runs between them.
The static LAG protocol is used so LACP is not part of what is tested.

It needs ports that support inline crypto MACsec, at 100G (the LAG MACsec
limit). It checks, in order:

  1. LagMode.LagL23Protocol was set to macsec and the macsec nodes exist
     (plan assumption 1) with the configured values read back (2).
  2. Both LAG macsec sessions come up.
  3. A 500 packet flow arrives complete.
  4. A capture on the receiving port holds MACsec frames (0x88E5) and no
     plain IPv4: the traffic really goes through MACsec.
Then, as a second test on the same session:

  5. get_metrics(macsec) answers by the LAG secure entity names, the rows
     are named after them and up (the row naming guess of assumption 8).

Run it alone:
    python -m pytest tests/macsec/test_macsec_hw_lag_b2b.py -sv

Set SNAPPI_NO_LAYER1=1 to leave the layer1 (speed) block out when the ports
are already at 100G and the chassis resource groups cannot be mapped.
"""

import os

import pytest

pytestmark = [
    pytest.mark.macsec_hw,
    pytest.mark.skipif(
        os.environ.get("GITHUB_ACTIONS") == "true",
        reason="HW MACSEC supported Chassis is not available in CI",
    ),
]

SAK = "f123456789abcdef0123456789abcdef"
PACKETS = 500


def _lag(config, n, port, mac, peer_mac):
    lag = config.lags.add()
    lag.name = "lag%d" % n
    lag.protocol.choice = "static"
    lag.protocol.static.lag_id = n
    lag_port = lag.ports.add()
    lag_port.port_name = port.name
    lag_port.ethernet.name = "lag_eth%d" % n
    lag_port.ethernet.mac = mac

    secy = lag_port.macsec.secure_entity
    secy.name = "lag_secy%d" % n
    secy.data_plane.choice = "encapsulation"
    crypto = secy.data_plane.encapsulation.crypto_engine
    crypto.choice = "encrypt_decrypt"
    crypto.encrypt_decrypt.hardware_acceleration.choice = "inline_crypto"
    secy.key_generation_protocol.choice = "static_key"
    static_key = secy.key_generation_protocol.static_key
    static_key.cipher_suite = "gcm_aes_128"
    static_key.confidentiality = True
    tx = static_key.tx.secure_channels.add()
    tx.system_id = mac
    tx.port_id = 1
    tx.saks.add().sak = SAK
    rx = static_key.rx.secure_channels.add()
    rx.dut_sci_system_id = peer_mac
    rx.dut_sci_port_id = 1
    rx.saks.add().sak = SAK
    return lag


def _device(config, n, lag, mac, ip, peer_ip):
    device = config.devices.add()
    device.name = "d%d" % n
    eth = device.ethernets.add()
    eth.name = "d_eth%d" % n
    eth.mac = mac
    eth.connection.choice = "lag_name"
    eth.connection.lag_name = lag.name
    ipv4 = eth.ipv4_addresses.add()
    ipv4.name = "ip%d" % n
    ipv4.address = ip
    ipv4.gateway = peer_ip
    ipv4.prefix = 24
    return ipv4


def _config(b2b_raw_config):
    config = b2b_raw_config
    config.flows.clear()
    config.captures.clear()
    p1, p2 = config.ports
    # the LAG SCI mac and the device mac differ: the device sends from its
    # own mac, the SecY identifies itself by the LAG port mac
    lag1 = _lag(config, 1, p1, "00:11:00:00:00:01", "00:11:00:00:00:02")
    lag2 = _lag(config, 2, p2, "00:11:00:00:00:02", "00:11:00:00:00:01")
    ip1 = _device(config, 1, lag1, "00:00:00:00:00:11", "10.1.1.1", "10.1.1.2")
    ip2 = _device(config, 2, lag2, "00:00:00:00:00:22", "10.1.1.2", "10.1.1.1")
    flow = config.flows.flow(name="f1")[-1]
    flow.packet.ethernet().ipv4()
    flow.tx_rx.device.tx_names = [ip1.name]
    flow.tx_rx.device.rx_names = [ip2.name]
    flow.size.fixed = 128
    flow.rate.pps = 100
    flow.duration.fixed_packets.packets = PACKETS
    flow.metrics.enable = True
    cap = config.captures.add()
    cap.name = "c1"
    cap.port_names = [p2.name]
    cap.format = cap.PCAPNG
    return config


def _macsec_nodes(api):
    ethernets = api._ixnetwork.Lag.find().ProtocolStack.find().Ethernet.find()
    return list(ethernets.Macsec.find())


def _sessions_up(api):
    nodes = _macsec_nodes(api)
    return len(nodes) == 2 and all(n.SessionStatus == ["up"] for n in nodes)


def _flow_stats(api):
    req = api.metrics_request()
    req.flow.flow_names = ["f1"]
    return api.get_metrics(req).flow_metrics[0]


def _ethertype(frame):
    """EtherType of a frame given as a list of bytes, skipping VLAN tags."""
    offset = 12
    while frame[offset : offset + 2] in ([0x81, 0x00], [0x88, 0xA8]):
        offset += 4
    return (frame[offset] << 8) | frame[offset + 1]


def test_one_port_lag_macsec_b2b(api, b2b_raw_config, utils):
    if utils.settings.speed != "speed_100_gbps":
        pytest.skip("LAG MACsec needs 100G ports (settings.speed)")
    config = _config(b2b_raw_config)
    if os.environ.get("SNAPPI_NO_LAYER1") == "1":
        # for a chassis whose ports are already at 100G and whose resource
        # groups the speed conversion cannot map (it matches the port number
        # against panel names such as "1.1"), skip the speed setting
        config.layer1.clear()

    # start from a clean session so nothing left over interferes
    api.set_config(api.config())
    try:
        api.set_config(config)
    except Exception as e:
        if "not supported on this port" in str(e):
            pytest.skip("ports do not support inline crypto MACsec")
        raise

    # 1. the LAG names macsec as its L2/3 protocol and the nodes exist
    lags = api._ixnetwork.Lag.find()
    assert len(lags) == 2
    for lag in lags:
        protocols = lag.LagMode.find().LagL23Protocol.Values
        print("%s LagL23Protocol %s" % (lag.Name, protocols))
        assert all("macsec" in value for value in protocols)
    nodes = _macsec_nodes(api)
    assert len(nodes) == 2
    for node in nodes:
        assert node.CipherSuite.Values == ["aes128"], node.CipherSuite.Values
        assert node.TxSakPoolSize == 1
        assert node.RxSakPoolSize == 1

    # 2. start and wait for both sessions
    cs = api.control_state()
    cs.choice = cs.PORT
    cs.port.choice = cs.port.CAPTURE
    cs.port.capture.state = cs.port.capture.START
    api.set_control_state(cs)
    cs = api.control_state()
    cs.protocol.all.state = cs.protocol.all.START
    api.set_control_state(cs)
    utils.wait_for(
        lambda: _sessions_up(api),
        "LAG MACsec sessions to be up",
        timeout_seconds=60,
    )

    # 3. traffic
    cs = api.control_state()
    cs.choice = cs.TRAFFIC
    cs.traffic.choice = cs.traffic.FLOW_TRANSMIT
    cs.traffic.flow_transmit.state = cs.traffic.flow_transmit.START
    api.set_control_state(cs)
    utils.wait_for(
        lambda: _flow_stats(api).frames_tx == PACKETS
        and _flow_stats(api).frames_rx == PACKETS,
        "flow counters to settle",
        timeout_seconds=60,
    )
    stats = _flow_stats(api)
    print("flow tx %s rx %s" % (stats.frames_tx, stats.frames_rx))
    assert stats.frames_tx == PACKETS
    assert stats.frames_rx == PACKETS

    # 4. the receiving port saw MACsec, not plain IPv4
    cs = api.control_state()
    cs.choice = cs.PORT
    cs.port.choice = cs.port.CAPTURE
    cs.port.capture.state = cs.port.capture.STOP
    api.set_control_state(cs)
    frames = utils.get_all_captures(api, config)[config.ports[1].name]
    macsec = [f for f in frames if _ethertype(f) == 0x88E5]
    plain = [f for f in frames if _ethertype(f) == 0x0800]
    print(
        "captured %d frames: %d MACsec (0x88e5), %d plain IPv4"
        % (len(frames), len(macsec), len(plain))
    )
    assert len(macsec) >= PACKETS
    assert len(plain) == 0


def test_one_port_lag_macsec_b2b_metrics(api):
    """5. get_metrics(macsec) answers by the LAG secure entity names, the
    rows are named after them and up (the row naming guess, plan assumption
    8). Runs on the session the test above configured and started, so it is
    skipped when that did not happen. Kept apart so the result of the traffic
    test does not depend on the statistics views."""
    config = getattr(api, "snappi_config", None)
    if config is None or [lag.name for lag in config.lags] != ["lag1", "lag2"]:
        pytest.skip("the one port LAG test did not configure the session")
    req = api.metrics_request()
    req.macsec.secure_entity_names = ["lag_secy1", "lag_secy2"]
    metrics = api.get_metrics(req).macsec_metrics
    for m in metrics:
        print("macsec %s: %s" % (m.name, m.serialize("dict")))
    assert sorted(m.name for m in metrics) == ["lag_secy1", "lag_secy2"]
    assert all(m.session_state == "up" for m in metrics)
