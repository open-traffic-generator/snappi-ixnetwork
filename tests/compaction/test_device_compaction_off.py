"""Device Group layout with device compaction disabled (SNAP-51 / SNAP-75).

Several OTG devices on one port that differ only in VLAN, MAC
and IP. By default the compactor merges them into a single Device Group with
multiplier = N, so the individual devices no longer exist as separate objects
in the IxNetwork UI.

With api.enable_device_compaction(False) every OTG device must get its own
Device Group with multiplier = 1, named after the device, what lets protocols
be started and stopped per device from the UI.

Needs a chassis. The device compaction option is reset to True after every
test because the api fixture is session scoped.
"""

import pytest

pytestmark = pytest.mark.e2e

DEVICE_COUNT = 3


@pytest.fixture
def restore_device_compaction(api):
    """Always re-enable compaction, otherwise later tests inherit it."""
    yield
    api.enable_device_compaction(True)


def add_hosts(config, connection_name, prefix, third_octet=10, use_lag=False):
    """Add DEVICE_COUNT devices that differ only in VLAN, MAC and IP.

    This is the shape the compactor merges by default.
    """
    names = []
    for i in range(1, DEVICE_COUNT + 1):
        name = "%s_vlan%d" % (prefix, i * 10)
        device = config.devices.device(name=name)[-1]
        eth = device.ethernets.add()
        if use_lag:
            eth.connection.lag_name = connection_name
        else:
            eth.connection.port_name = connection_name
        eth.name = "eth_%s" % name
        eth.mac = "00:1a:c5:%02d:%02d:01" % (third_octet, i)
        eth.mtu = 1500

        vlan = eth.vlans.add()
        vlan.name = "vlan_%s" % name
        vlan.id = i * 10

        ip = eth.ipv4_addresses.add()
        ip.name = "ipv4_%s" % name
        ip.address = "10.%d.1.%d" % (i, third_octet)
        ip.gateway = "10.%d.1.%d" % (i, 20 if third_octet == 10 else 10)
        ip.prefix = 24

        names.append(name)
    return names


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

    # allows taking over ports that may already be in use
    config.options.port_options.location_preemption = True
    return config, tx, rx


def device_groups(api):
    """Return {topology name: [(device group name, multiplier), ...]}."""
    layout = {}
    for topology in api._ixnetwork.Topology.find():
        layout[topology.Name] = [
            (dg.Name, int(dg.Multiplier)) for dg in topology.DeviceGroup.find()
        ]
    return layout


def populated(layout):
    """Topologies that actually hold Device Groups."""
    return [dgs for dgs in layout.values() if len(dgs) > 0]


def test_devices_are_merged_by_default(api, utils):
    """Default behaviour must be unchanged: one DG, multiplier = N.

    This is the behaviour Cisco objected to, kept as a guard so the option
    cannot silently become the default.
    """
    api.enable_device_compaction(True)
    config, tx, _ = base_config(api, utils)
    add_hosts(config, tx.name, "host_tx")

    api.set_config(config)

    topologies = populated(device_groups(api))
    assert len(topologies) == 1
    assert len(topologies[0]) == 1
    assert topologies[0][0][1] == DEVICE_COUNT


def test_devices_not_merged_when_compaction_disabled(
    api, utils, restore_device_compaction
):
    """One Device Group per OTG device, multiplier 1, device's own name."""
    api.enable_device_compaction(False)
    config, tx, _ = base_config(api, utils)
    names = add_hosts(config, tx.name, "host_tx")

    api.set_config(config)

    topologies = populated(device_groups(api))
    assert len(topologies) == 1

    found = topologies[0]
    assert len(found) == DEVICE_COUNT
    assert sorted(name for name, _ in found) == sorted(names)
    assert [multiplier for _, multiplier in found] == [1] * DEVICE_COUNT


def test_lag_devices_not_merged_when_compaction_disabled(
    api, utils, restore_device_compaction
):
    """Devices behind a LAG take the same path and must not be merged either.
    """
    api.enable_device_compaction(False)
    config = api.config()
    port1, port2 = config.ports.port(
        name="txp1", location=utils.settings.ports[0]
    ).port(name="txp2", location=utils.settings.ports[1])

    config.layer1.layer1(
        name="l1",
        port_names=[port1.name, port2.name],
        speed=utils.settings.speed,
        media=utils.settings.media,
    )

    lag = config.lags.lag(name="lag1")[-1]
    lag_port = lag.ports.port(port_name=port1.name)[-1]
    lag.protocol.static.lag_id = 1
    lag_port.ethernet.name = "lag_eth1"
    lag_port.ethernet.mac = "00:11:02:00:00:01"

    config.options.port_options.location_preemption = True
    names = add_hosts(config, lag.name, "host_lag", use_lag=True)

    api.set_config(config)

    topologies = populated(device_groups(api))
    assert len(topologies) == 1

    found = topologies[0]
    assert len(found) == DEVICE_COUNT
    assert sorted(name for name, _ in found) == sorted(names)
    assert [multiplier for _, multiplier in found] == [1] * DEVICE_COUNT


def test_device_flow_endpoints_when_compaction_disabled(
    api, utils, restore_device_compaction
):
    """A device-based flow must still resolve to the right endpoints.

    With compaction on, a merged device group is addressed through the
    scalable endpoint path, using the index and multiplier recorded by
    set_scalable. With it off nothing is compacted, so the traffic item is
    expected to use plain source and destination endpoints instead, and
    api.dev_compacted stays empty.
    """
    api.enable_device_compaction(False)
    config, tx, rx = base_config(api, utils)
    tx_names = add_hosts(config, tx.name, "host_tx", third_octet=10)
    rx_names = add_hosts(config, rx.name, "host_rx", third_octet=20)

    flow = config.flows.flow(name="f1")[-1]
    flow.tx_rx.device.tx_names = ["ipv4_%s" % tx_names[0]]
    flow.tx_rx.device.rx_names = ["ipv4_%s" % rx_names[0]]
    flow.packet.ethernet().vlan().ipv4()
    flow.size.fixed = 128
    flow.duration.fixed_packets.packets = 100

    api.set_config(config)

    # Nothing was compacted, so the per-device name mapping stays empty and
    # ProtocolMetrics._update_actual_dev_name becomes a no-op.
    assert api.dev_compacted == {}

    endpoint_sets = api._ixnetwork.Traffic.TrafficItem.find()[
        0
    ].EndpointSet.find()
    assert len(endpoint_sets) == 1
    assert len(endpoint_sets[0].Sources) == 1
    assert len(endpoint_sets[0].Destinations) == 1
    # The scalable fallback belongs to the compacted path only.
    assert list(endpoint_sets[0].ScalableSources) == []
    assert list(endpoint_sets[0].ScalableDestinations) == []


if __name__ == "__main__":
    pytest.main(["-vv", "-s", __file__])
