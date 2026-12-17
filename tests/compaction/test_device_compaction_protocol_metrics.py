"""Per-device protocol metrics with device compaction on and off.

Three device pairs, one VLAN and subnet per pair, running BGPv4 or ISIS. The
devices share a configuration shape, so by default they are merged into one
Device Group per port. With api.enable_device_compaction(False) each device
is its own Device Group.

Either way, get_metrics must return one row per device, under that device's
own name, with the session up. With compaction on the rows are recovered
through api.dev_compacted; with it off that mapping is empty and names match
the Device Groups directly.
"""

import pytest

pytestmark = pytest.mark.e2e

PAIRS = 3


def base_config(api, utils):
    config = api.config()
    tx, rx = config.ports.port(
        name="tx", location=utils.settings.ports[0]
    ).port(name="rx", location=utils.settings.ports[1])
    layer1 = config.layer1.layer1()[0]
    layer1.name = "l1"
    layer1.port_names = [tx.name, rx.name]
    layer1.media = utils.settings.media
    layer1.speed = utils.settings.speed
    config.options.port_options.location_preemption = True
    return config, tx, rx


def add_device(config, port, name, vlan_id, mac, address, gateway):
    device = config.devices.device(name=name)[-1]
    eth = device.ethernets.add()
    eth.connection.port_name = port.name
    eth.name = "eth_%s" % name
    eth.mac = mac
    vlan = eth.vlans.add()
    vlan.name = "vlan_%s" % name
    vlan.id = vlan_id
    ip = eth.ipv4_addresses.add()
    ip.name = "ip_%s" % name
    ip.address = address
    ip.gateway = gateway
    ip.prefix = 24
    return device, eth, ip


def layout(api):
    return {
        topo.Name: [
            (dg.Name, int(dg.Multiplier)) for dg in topo.DeviceGroup.find()
        ]
        for topo in api._ixnetwork.Topology.find()
    }


def print_layout(api):
    for topo_name, dgs in layout(api).items():
        print("  %s" % topo_name)
        for dg_name, mult in dgs:
            print("      DG %-22s multiplier=%d" % (dg_name, mult))


# ---------------------------------------------------------------------------
# BGPv4
# ---------------------------------------------------------------------------


def build_bgp(api, utils):
    config, tx, rx = base_config(api, utils)
    names = []
    for i in range(1, PAIRS + 1):
        for side, port, host, peer_host, octet in (
            ("tx", tx, 1, 2, "11"),
            ("rx", rx, 2, 1, "22"),
        ):
            name = "bgp_%s_vlan%d" % (side, i * 10)
            device, _, ip = add_device(
                config,
                port,
                name,
                i * 10,
                "00:%s:00:00:00:%02d" % (octet, i),
                "10.%d.1.%d" % (i, host),
                "10.%d.1.%d" % (i, peer_host),
            )
            device.bgp.router_id = "192.%d.0.%d" % (i, host)
            bgp_int = device.bgp.ipv4_interfaces.add()
            bgp_int.ipv4_name = ip.name
            peer = bgp_int.peers.add()
            peer.name = "peer_%s" % name
            peer.peer_address = "10.%d.1.%d" % (i, peer_host)
            peer.as_type = "ibgp"
            peer.as_number = 10
            names.append(name)
    return config, names


def bgp_rows(api):
    req = api.metrics_request()
    req.bgpv4.peer_names = []
    req.bgpv4.column_names = ["session_state"]
    return api.get_metrics(req).bgpv4_metrics


def bgp_all_up(api, expected):
    rows = bgp_rows(api)
    if len(rows) != expected:
        return False
    return all(r.session_state == "up" for r in rows)


@pytest.mark.parametrize("device_compaction", [False, True])
def test_bgp_metrics_per_device(api, utils, device_compaction):
    api.enable_device_compaction(device_compaction)
    try:
        api.set_config(api.config())
        config, names = build_bgp(api, utils)
        api.set_config(config)

        print("\n===== BGP, device_compaction=%s =====" % device_compaction)
        print_layout(api)
        print("  dev_compacted: %s" % api.dev_compacted)

        utils.start_protocols(api)
        utils.wait_for(
            lambda: bgp_all_up(api, len(names)),
            "all BGP sessions up",
            timeout_seconds=90,
        )

        rows = bgp_rows(api)
        for r in rows:
            print(
                "  metric row %-18s session_state=%s"
                % (r.name, r.session_state)
            )

        assert len(rows) == len(names)
        assert sorted(r.name for r in rows) == sorted(names)
        assert all(r.session_state == "up" for r in rows)
    finally:
        api.enable_device_compaction(True)


# ---------------------------------------------------------------------------
# ISIS
# ---------------------------------------------------------------------------


def build_isis(api, utils):
    config, tx, rx = base_config(api, utils)
    names = []
    for i in range(1, PAIRS + 1):
        for side, port, host, peer_host, octet, sys_prefix in (
            ("tx", tx, 1, 2, "33", "67"),
            ("rx", rx, 2, 1, "44", "68"),
        ):
            name = "isis_%s_vlan%d" % (side, i * 10)
            device, eth, ip = add_device(
                config,
                port,
                name,
                i * 10,
                "00:%s:00:00:00:%02d" % (octet, i),
                "20.%d.1.%d" % (i, host),
                "20.%d.1.%d" % (i, peer_host),
            )
            isis = device.isis
            isis.name = "router_%s" % name
            isis.system_id = "%s00000000%02d" % (sys_prefix, i)
            isis.basic.ipv4_te_router_id = ip.address
            isis.basic.hostname = name
            isis.basic.enable_wide_metric = True
            isis.advanced.area_addresses = ["490001"]
            intf = isis.interfaces.add()
            intf.eth_name = eth.name
            intf.name = "intf_%s" % name
            intf.network_type = "point_to_point"
            intf.level_type = "level_1"
            names.append(name)
    return config, names


def isis_rows(api):
    req = api.metrics_request()
    req.isis.router_names = []
    req.isis.column_names = ["l1_sessions_up"]
    return api.get_metrics(req).isis_metrics


def isis_all_up(api, expected):
    rows = isis_rows(api)
    if len(rows) != expected:
        return False
    return all(r.l1_sessions_up == 1 for r in rows)


@pytest.mark.parametrize("device_compaction", [False, True])
def test_isis_metrics_per_device(api, utils, device_compaction):
    api.enable_device_compaction(device_compaction)
    try:
        api.set_config(api.config())
        config, names = build_isis(api, utils)
        api.set_config(config)

        print("\n===== ISIS, device_compaction=%s =====" % device_compaction)
        print_layout(api)
        print("  dev_compacted: %s" % api.dev_compacted)

        utils.start_protocols(api)
        utils.wait_for(
            lambda: isis_all_up(api, len(names)),
            "all ISIS L1 sessions up",
            timeout_seconds=120,
        )

        rows = isis_rows(api)
        for r in rows:
            print(
                "  metric row %-18s l1_sessions_up=%s"
                % (r.name, r.l1_sessions_up)
            )

        assert len(rows) == len(names)
        assert sorted(r.name for r in rows) == sorted(names)
        assert all(r.l1_sessions_up == 1 for r in rows)
    finally:
        api.enable_device_compaction(True)


if __name__ == "__main__":
    pytest.main(["-vv", "-s", __file__])
