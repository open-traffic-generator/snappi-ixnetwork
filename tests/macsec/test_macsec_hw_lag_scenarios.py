"""Hardware MACsec over a LAG: the scenarios of the PR review comment.

  1. LACP over MACsec members, LACP encrypted and LACP in the clear
     (macsec.exclude_protocols.per_protocol.lacp).
  2. LAG member failover with MACsec members: a member link goes down and
     comes back, IP, BGP and traffic stay good (static LAG and LACP).
  3. BGP messages larger than the default 1500 byte MTU (a big route
     range), with the device Ethernet MTU raised to the member MTU minus
     the MACsec overhead (LagMacsec.device_mtu).

Topology, one LAG on each side, members cabled pairwise:

    lag1 [ports[0] (, ports[2])] ===== lag2 [ports[1] (, ports[3])]

Tests 1 and 3 need two ports, the failover test needs four
(tests/settings.json "ports"). All need ports with inline crypto MACsec at
100G. Run them with:
    python -m pytest tests/macsec/test_macsec_hw_lag_scenarios.py -sv

Set SNAPPI_NO_LAYER1=1 to leave the layer1 (speed) block out when the ports
are already at 100G and the chassis resource groups cannot be mapped.
"""

import os
import time

import pytest

from snappi_ixnetwork.device.lag_macsec import MACSEC_OVERHEAD

pytestmark = [
    pytest.mark.macsec_hw,
    pytest.mark.skipif(
        os.environ.get("GITHUB_ACTIONS") == "true",
        reason="HW MACSEC supported Chassis is not available in CI",
    ),
]

SAK = "f123456789abcdef0123456789abcdef"
PACKETS = 500
ETH_LACP = 0x8809
ETH_MACSEC = 0x88E5
ETH_IPV4 = 0x0800


# ----------------------------------------------------------------------
# config builders
# ----------------------------------------------------------------------
def _lag(config, n, ports, protocol, lacp_in_clear=False, member_mtu=None):
    """LAG n with one member per port in ports. Member i of LAG 1 is cabled
    to member i of LAG 2, so its SCI and key mirror the peer member."""
    lag = config.lags.add()
    lag.name = "lag%d" % n
    peer = 2 if n == 1 else 1
    if protocol == "lacp":
        lag.protocol.choice = "lacp"
        lag.protocol.lacp.actor_system_id = "00:%d%d:03:00:00:03" % (n, n)
        lag.protocol.lacp.actor_system_priority = 1
        lag.protocol.lacp.actor_key = n
    else:
        lag.protocol.choice = "static"
        lag.protocol.static.lag_id = n
    for i, port in enumerate(ports):
        mac = "00:1%d:00:00:00:0%d" % (n, i + 1)
        peer_mac = "00:1%d:00:00:00:0%d" % (peer, i + 1)
        sak = SAK[:-1] + str(i)
        member = lag.ports.add()
        member.port_name = port.name
        member.ethernet.name = "lag%d_eth%d" % (n, i + 1)
        member.ethernet.mac = mac
        if member_mtu is not None:
            member.ethernet.mtu = member_mtu
        if protocol == "lacp":
            member.lacp.actor_port_number = i + 1
            member.lacp.actor_port_priority = 1
        _macsec(member, "lag%d_secy%d" % (n, i + 1), mac, peer_mac, sak)
        if lacp_in_clear:
            exclude = member.macsec.exclude_protocols
            exclude.choice = "per_protocol"
            exclude.per_protocol.lacp = True
    return lag


def _macsec(member, name, mac, peer_mac, sak):
    secy = member.macsec.secure_entity
    secy.name = name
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
    tx.saks.add().sak = sak
    rx = static_key.rx.secure_channels.add()
    rx.dut_sci_system_id = peer_mac
    rx.dut_sci_port_id = 1
    rx.saks.add().sak = sak


def _device(config, n, lag, with_bgp=False, routes=0):
    """Device n over lag, 10.1.1.n. Returns the IPv4 address object."""
    peer = 2 if n == 1 else 1
    device = config.devices.add()
    device.name = "d%d" % n
    eth = device.ethernets.add()
    eth.name = "d_eth%d" % n
    eth.mac = "00:00:00:00:00:%d%d" % (n, n)
    eth.connection.choice = "lag_name"
    eth.connection.lag_name = lag.name
    ipv4 = eth.ipv4_addresses.add()
    ipv4.name = "ip%d" % n
    ipv4.address = "10.1.1.%d" % n
    ipv4.gateway = "10.1.1.%d" % peer
    ipv4.prefix = 24
    if with_bgp:
        bgp = device.bgp
        bgp.router_id = "192.0.0.%d" % n
        interface = bgp.ipv4_interfaces.add()
        interface.ipv4_name = ipv4.name
        bgp_peer = interface.peers.add()
        bgp_peer.name = "bgp%d" % n
        bgp_peer.peer_address = "10.1.1.%d" % peer
        bgp_peer.as_type = "ibgp"
        bgp_peer.as_number = 65000
        if routes > 0:
            rr = bgp_peer.v4_routes.add(name="routes%d" % n)
            rr.addresses.add(
                address="%d.0.0.0" % (100 + n),
                prefix=32,
                count=routes,
                step=1,
            )
    return ipv4


def _config(api, utils, n_ports, protocol, **lag_options):
    """Ports, layer1 and the two LAGs. The caller adds devices and flows."""
    if len(utils.settings.ports) < n_ports:
        pytest.skip("needs %d ports in tests/settings.json" % n_ports)
    if utils.settings.speed != "speed_100_gbps":
        pytest.skip("LAG MACsec needs 100G ports (settings.speed)")
    config = api.config()
    # side 1 is ports[0], ports[2], side 2 is ports[1], ports[3]
    side1 = [
        config.ports.port(name="a1", location=utils.settings.ports[0])[-1]
    ]
    side2 = [
        config.ports.port(name="b1", location=utils.settings.ports[1])[-1]
    ]
    if n_ports == 4:
        side1.append(
            config.ports.port(name="a2", location=utils.settings.ports[2])[-1]
        )
        side2.append(
            config.ports.port(name="b2", location=utils.settings.ports[3])[-1]
        )
    if os.environ.get("SNAPPI_NO_LAYER1") != "1":
        layer1 = config.layer1.layer1()[0]
        layer1.name = "l1"
        layer1.port_names = [p.name for p in config.ports]
        layer1.media = utils.settings.media
        layer1.speed = utils.settings.speed
    config.options.port_options.location_preemption = True
    lag1 = _lag(config, 1, side1, protocol, **lag_options)
    lag2 = _lag(config, 2, side2, protocol, **lag_options)
    return config, lag1, lag2, side1, side2


def _flow(config, tx, rx, packets=None, pps=100):
    flow = config.flows.flow(name="f1")[-1]
    flow.packet.ethernet().ipv4()
    flow.tx_rx.device.tx_names = [tx.name]
    flow.tx_rx.device.rx_names = [rx.name]
    flow.size.fixed = 128
    flow.rate.pps = pps
    if packets is not None:
        flow.duration.fixed_packets.packets = packets
    else:
        flow.duration.choice = flow.duration.CONTINUOUS
    flow.metrics.enable = True
    return flow


def _capture(config, port):
    cap = config.captures.add()
    cap.name = "c1"
    cap.port_names = [port.name]
    cap.format = cap.PCAPNG


def _apply(api, config):
    # start from a clean session so nothing left over interferes
    api.set_config(api.config())
    try:
        api.set_config(config)
    except Exception as e:
        if "not supported on this port" in str(e):
            pytest.skip("ports do not support inline crypto MACsec")
        raise


# ----------------------------------------------------------------------
# state helpers
# ----------------------------------------------------------------------
def _lag_nodes(api, node):
    ethernets = api._ixnetwork.Lag.find().ProtocolStack.find().Ethernet.find()
    return list(getattr(ethernets, node).find())


def _macsec_up(api, members):
    """Every macsec node (one per LAG) reports all its members up."""
    nodes = _lag_nodes(api, "Macsec")
    return len(nodes) == 2 and all(
        list(n.SessionStatus) == ["up"] * members for n in nodes
    )


def _lacp_up(api, members):
    states = list(
        api._ixnetwork.Lag.find()
        .ProtocolStack.find()
        .Ethernet.find()
        .Lagportlacp.find()
        .SessionStatus
    )
    return len(states) == 2 * members and all(s == "up" for s in states)


def _bgp_metrics(api):
    req = api.metrics_request()
    req.bgpv4.peer_names = []
    return api.get_metrics(req).bgpv4_metrics


def _bgp_up(api):
    metrics = _bgp_metrics(api)
    return len(metrics) == 2 and all(m.session_state == "up" for m in metrics)


def _flow_stats(api):
    req = api.metrics_request()
    req.flow.flow_names = ["f1"]
    return api.get_metrics(req).flow_metrics[0]


def _start(api, protocols=True, capture_port=False):
    if capture_port:
        cs = api.control_state()
        cs.choice = cs.PORT
        cs.port.choice = cs.port.CAPTURE
        cs.port.capture.state = cs.port.capture.START
        api.set_control_state(cs)
    if protocols:
        cs = api.control_state()
        cs.protocol.all.state = cs.protocol.all.START
        api.set_control_state(cs)


def _traffic(api, state):
    cs = api.control_state()
    cs.choice = cs.TRAFFIC
    cs.traffic.choice = cs.traffic.FLOW_TRANSMIT
    cs.traffic.flow_transmit.state = state
    api.set_control_state(cs)


def _link(api, port_names, state):
    cs = api.control_state()
    cs.choice = cs.PORT
    cs.port.choice = cs.port.LINK
    cs.port.link.port_names = port_names
    cs.port.link.state = state
    api.set_control_state(cs)


def _ethertype(frame):
    """EtherType of a frame given as a list of bytes, skipping VLAN tags."""
    offset = 12
    while frame[offset : offset + 2] in ([0x81, 0x00], [0x88, 0xA8]):
        offset += 4
    return (frame[offset] << 8) | frame[offset + 1]


def _stop_and_get_frames(api, utils, config, port):
    cs = api.control_state()
    cs.choice = cs.PORT
    cs.port.choice = cs.port.CAPTURE
    cs.port.capture.state = cs.port.capture.STOP
    api.set_control_state(cs)
    frames = utils.get_all_captures(api, config)[port.name]
    counts = {}
    for frame in frames:
        counts[_ethertype(frame)] = counts.get(_ethertype(frame), 0) + 1
    print(
        "captured %d frames: %s"
        % (len(frames), {hex(k): v for k, v in counts.items()})
    )
    return counts


def _frames_rx_grows(api, utils, what, seconds=3):
    """frames_rx is rising: two readings seconds apart differ."""
    before = _flow_stats(api).frames_rx
    time.sleep(seconds)
    after = _flow_stats(api).frames_rx
    print("%s: frames_rx %s -> %s" % (what, before, after))
    return after > before


# ----------------------------------------------------------------------
# 1. LACP encrypted and in the clear
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    "lacp_in_clear", [False, True], ids=["lacp_encrypted", "lacp_in_clear"]
)
def test_lacp_over_macsec_lag(api, utils, lacp_in_clear):
    """LACP forms over a MACsec member in both modes. In the clear the LACPDUs
    (0x8809) cross the wire as they are, encrypted none is seen: they travel
    inside MACsec (0x88e5). IP traffic is MACsec either way."""
    config, lag1, lag2, _, side2 = _config(
        api, utils, 2, "lacp", lacp_in_clear=lacp_in_clear
    )
    ip1 = _device(config, 1, lag1)
    ip2 = _device(config, 2, lag2)
    _flow(config, ip1, ip2, packets=PACKETS)
    _capture(config, side2[0])
    _apply(api, config)

    _start(api, capture_port=True)
    utils.wait_for(
        lambda: _lacp_up(api, 1), "LACP sessions up", timeout_seconds=60
    )
    utils.wait_for(
        lambda: _macsec_up(api, 1), "MACsec sessions up", timeout_seconds=60
    )

    _traffic(api, "start")
    utils.wait_for(
        lambda: _flow_stats(api).frames_rx == PACKETS,
        "all %d packets received" % PACKETS,
        timeout_seconds=60,
    )
    assert _flow_stats(api).frames_tx == PACKETS

    counts = _stop_and_get_frames(api, utils, config, side2[0])
    assert counts.get(ETH_MACSEC, 0) >= PACKETS
    assert counts.get(ETH_IPV4, 0) == 0
    if lacp_in_clear:
        assert counts.get(ETH_LACP, 0) > 0, "no clear LACPDU on the wire"
    else:
        assert counts.get(ETH_LACP, 0) == 0, "LACPDU left the port in clear"


# ----------------------------------------------------------------------
# 2. member failover
# ----------------------------------------------------------------------
@pytest.mark.parametrize("protocol", ["static", "lacp"])
def test_lag_member_failover_with_macsec(api, utils, protocol):
    """Two MACsec members per LAG. One member link goes down: BGP stays
    established without a flap and traffic keeps flowing over the remaining
    member. The member comes back, its MACsec (and LACP) session returns and
    traffic and BGP are still good."""
    config, lag1, lag2, side1, _ = _config(api, utils, 4, protocol)
    _device(config, 1, lag1, with_bgp=True, routes=10)
    _device(config, 2, lag2, with_bgp=True, routes=10)
    _flow(
        config,
        config.devices[0].ethernets[0].ipv4_addresses[0],
        config.devices[1].ethernets[0].ipv4_addresses[0],
        pps=1000,
    )
    _apply(api, config)

    _start(api)
    utils.wait_for(
        lambda: _macsec_up(api, 2), "MACsec sessions up", timeout_seconds=90
    )
    if protocol == "lacp":
        utils.wait_for(
            lambda: _lacp_up(api, 2), "LACP sessions up", timeout_seconds=60
        )
    utils.wait_for(lambda: _bgp_up(api), "BGP sessions up", timeout_seconds=90)
    _traffic(api, "start")
    utils.wait_for(
        lambda: _frames_rx_grows(api, utils, "before failover", 2),
        "traffic flowing",
        timeout_seconds=30,
    )

    # fail one member of lag1
    _link(api, [side1[0].name], "down")
    time.sleep(10)
    assert _bgp_up(api), "BGP lost after the member went down"
    assert _frames_rx_grows(api, utils, "after member down")
    assert all(m.session_flap_count == 0 for m in _bgp_metrics(api))

    # and bring it back
    _link(api, [side1[0].name], "up")
    utils.wait_for(
        lambda: _macsec_up(api, 2),
        "MACsec sessions up after the member returned",
        timeout_seconds=90,
    )
    if protocol == "lacp":
        utils.wait_for(
            lambda: _lacp_up(api, 2),
            "LACP sessions up after the member returned",
            timeout_seconds=60,
        )
    assert _bgp_up(api), "BGP lost after the member came back"
    assert _frames_rx_grows(api, utils, "after member up")
    assert all(m.session_flap_count == 0 for m in _bgp_metrics(api))


# ----------------------------------------------------------------------
# 3. BGP messages above the default MTU
# ----------------------------------------------------------------------
ROUTES = 20000


@pytest.mark.parametrize(
    "member_mtu",
    [None, 9100],
    ids=["default_mtu", "jumbo_member_mtu"],
)
def test_large_bgp_over_macsec_lag(api, utils, member_mtu):
    """A big route range makes BGP UPDATEs of several KB. The device Ethernet
    takes max(its MTU, member MTU - MACsec overhead): untouched with the
    default member MTU, raised with a jumbo one. The sessions come up and
    every route is learned."""
    config, lag1, lag2, _, _ = _config(
        api, utils, 2, "lacp", member_mtu=member_mtu
    )
    _device(config, 1, lag1, with_bgp=True, routes=ROUTES)
    _device(config, 2, lag2, with_bgp=True, routes=ROUTES)
    _apply(api, config)

    expected_mtu = 1500 if member_mtu is None else member_mtu - MACSEC_OVERHEAD
    mtus = [
        str(v)
        for eth in api._ixnetwork.Topology.find()
        .DeviceGroup.find()
        .Ethernet.find()
        for v in eth.Mtu.Values
    ]
    print("device Ethernet MTU on the server: %s" % mtus)
    assert mtus == [str(expected_mtu)] * 2

    _start(api)
    utils.wait_for(
        lambda: _macsec_up(api, 1), "MACsec sessions up", timeout_seconds=60
    )
    utils.wait_for(lambda: _bgp_up(api), "BGP sessions up", timeout_seconds=90)

    def learned():
        metrics = _bgp_metrics(api)
        return all(
            m.routes_received == ROUTES and m.routes_advertised == ROUTES
            for m in metrics
        )

    utils.wait_for(
        learned, "all %d routes exchanged" % ROUTES, timeout_seconds=180
    )
    assert _bgp_up(api)
    assert all(m.session_flap_count == 0 for m in _bgp_metrics(api))
