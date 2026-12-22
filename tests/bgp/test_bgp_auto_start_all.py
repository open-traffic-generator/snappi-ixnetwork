"""Tests for snappi-ixnetwork issue #686.

https://github.com/open-traffic-generator/snappi-ixnetwork/issues/686

config.options.protocol_options.auto_start_all (default true) must control
whether set_config initiates protocol session negotiation:
  - true : set_config alone brings the BGP sessions up, no explicit
           set_control_state(protocol start) is needed
  - false: set_config only creates the resources/interfaces; sessions stay
           not started until protocols are started with set_control_state

Before the fix set_config only started the Ethernet/IP interfaces whenever a
protocol such as BGP was configured, so the sessions never negotiated and
auto_start_all was never read.

The BGP session status is read back from IxNetwork (restpy) rather than
through get_metrics, because reading BGP metrics before a session exists
makes the request spin for ~90s instead of failing fast (see the issue).
"""


def _build_bgp_b2b_config(api, b2b_raw_config, auto_start_all=None):
    """Two BGPv4 devices back-to-back over the fixture's ports. When
    ``auto_start_all`` is given it is set explicitly, otherwise the OTG
    default (true) is left untouched."""
    api.set_config(api.config())
    b2b_raw_config.flows.clear()

    p1, p2 = b2b_raw_config.ports
    d1, d2 = b2b_raw_config.devices.device(name="tx_bgp").device(name="rx_bgp")

    eth1, eth2 = d1.ethernets.add(), d2.ethernets.add()
    eth1.connection.port_name, eth2.connection.port_name = p1.name, p2.name
    eth1.mac, eth2.mac = "00:00:00:00:00:11", "00:00:00:00:00:22"
    ip1, ip2 = eth1.ipv4_addresses.add(), eth2.ipv4_addresses.add()
    bgp1, bgp2 = d1.bgp, d2.bgp

    eth1.name, eth2.name = "eth1", "eth2"
    ip1.name, ip2.name = "ip1", "ip2"
    bgp1.router_id, bgp2.router_id = "192.0.0.1", "192.0.0.2"
    bgp1_int, bgp2_int = bgp1.ipv4_interfaces.add(), bgp2.ipv4_interfaces.add()
    bgp1_int.ipv4_name, bgp2_int.ipv4_name = ip1.name, ip2.name
    bgp1_peer, bgp2_peer = bgp1_int.peers.add(), bgp2_int.peers.add()
    bgp1_peer.name, bgp2_peer.name = "bgp1", "bgp2"

    ip1.address, ip1.gateway, ip1.prefix = "10.1.1.1", "10.1.1.2", 24
    ip2.address, ip2.gateway, ip2.prefix = "10.1.1.2", "10.1.1.1", 24

    bgp1_peer.peer_address, bgp2_peer.peer_address = "10.1.1.2", "10.1.1.1"
    bgp1_peer.as_type = bgp2_peer.as_type = "ibgp"
    bgp1_peer.as_number = bgp2_peer.as_number = 10

    if auto_start_all is not None:
        b2b_raw_config.options.protocol_options.auto_start_all = auto_start_all
    return b2b_raw_config


def _bgp_session_status(api):
    """Return the IxNetwork BGP peer SessionStatus values (e.g. 'up',
    'down', 'notStarted') for every BGPv4 peer in the topology."""
    peers = (
        api._ixnetwork.Topology.find()
        .DeviceGroup.find()
        .Ethernet.find()
        .Ipv4.find()
        .BgpIpv4Peer.find()
    )
    status = []
    for peer in peers:
        status.extend(peer.SessionStatus)
    return status


def _bgp_sessions_up(api):
    status = _bgp_session_status(api)
    print("BGP session status: %s" % status)
    return len(status) == 2 and all(s == "up" for s in status)


def _stop_protocols(api):
    cs = api.control_state()
    cs.protocol.all.state = cs.protocol.all.STOP
    api.set_control_state(cs)


def test_bgp_auto_start_all_default_starts_sessions(
    api, b2b_raw_config, utils
):
    """
    auto_start_all left at its default (true).

    Configure two BGPv4 devices back-to-back and apply with set_config only
    (no set_control_state protocol start).

    Validate,
    - both BGP sessions negotiate and come up on their own
    """
    config = _build_bgp_b2b_config(api, b2b_raw_config)
    api.set_config(config)
    try:
        utils.wait_for(
            lambda: _bgp_sessions_up(api),
            "BGP sessions to come up after set_config alone",
            timeout_seconds=60,
        )
    finally:
        _stop_protocols(api)


def test_bgp_auto_start_all_true_starts_sessions(api, b2b_raw_config, utils):
    """
    auto_start_all explicitly true behaves the same as the default.

    Validate,
    - both BGP sessions come up after set_config alone
    """
    config = _build_bgp_b2b_config(api, b2b_raw_config, auto_start_all=True)
    api.set_config(config)
    try:
        utils.wait_for(
            lambda: _bgp_sessions_up(api),
            "BGP sessions to come up after set_config alone",
            timeout_seconds=60,
        )
    finally:
        _stop_protocols(api)


def test_bgp_auto_start_all_false_leaves_sessions_stopped(
    api, b2b_raw_config, utils
):
    """
    auto_start_all = false: set_config must not initiate negotiation.

    Validate,
    - right after set_config the BGP sessions are not started
    - they stay not started until protocols are started explicitly
    - starting them with set_control_state then brings them up
    """
    config = _build_bgp_b2b_config(api, b2b_raw_config, auto_start_all=False)
    api.set_config(config)
    try:
        status = _bgp_session_status(api)
        print("BGP session status after set_config: %s" % status)
        assert len(status) == 2, "expected 2 BGP peers, got %s" % status
        assert all(s == "notStarted" for s in status), (
            "auto_start_all=false but set_config started the BGP "
            "sessions: %s" % status
        )

        utils.start_protocols(api)
        utils.wait_for(
            lambda: _bgp_sessions_up(api),
            "BGP sessions to come up after an explicit protocol start",
            timeout_seconds=60,
        )
    finally:
        _stop_protocols(api)
