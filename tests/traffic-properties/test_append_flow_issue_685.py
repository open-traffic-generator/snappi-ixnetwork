"""Hardware validation for issue #685: append_config and the packet stack of
an appended flow.

Needs two ports back to back (tests/settings.json). After each append the
packet stack of every traffic item is read back from IxNetwork and compared
with the headers that were configured.
"""

import pytest

from snappi_ixnetwork.exceptions import SnappiIxnException


def _base_config(api, utils, devices=False):
    config = api.config()
    p1, p2 = config.ports.port(
        name="tx", location=utils.settings.ports[0]
    ).port(name="rx", location=utils.settings.ports[1])
    config.layer1.layer1(
        name="layer1",
        port_names=[p.name for p in config.ports],
        speed=utils.settings.speed,
        media=utils.settings.media,
    )
    config.options.port_options.location_preemption = True
    if devices:
        for i, (port, addr, gw) in enumerate(
            (
                (p1, "192.168.90.1", "192.168.90.2"),
                (p2, "192.168.90.2", "192.168.90.1"),
            ),
            start=1,
        ):
            device = config.devices.device(name="dev%d" % i)[-1]
            eth = device.ethernets.add()
            eth.name = "dev%d_eth" % i
            eth.mac = "00:11:22:33:44:0%d" % i
            eth.connection.port_name = port.name
            ip = eth.ipv4_addresses.add()
            ip.name = "dev%d_ipv4" % i
            ip.address, ip.gateway, ip.prefix = addr, gw, 24
    return config


def _flow(flows, name, headers, device=True):
    flow = flows.flow(name=name)[-1]
    if device:
        flow.tx_rx.device.tx_names = ["dev1_ipv4"]
        flow.tx_rx.device.rx_names = ["dev2_ipv4"]
    else:
        flow.tx_rx.port.tx_name = "tx"
        flow.tx_rx.port.rx_name = "rx"
    flow.size.fixed = 128
    flow.rate.pps = 1000
    flow.duration.fixed_packets.packets = 10
    for header in headers:
        getattr(flow.packet, header)()
    return flow


def _append(api, *flows):
    request = api.config_append()
    entry = request.config_append_list.add()
    for flow in flows:
        entry.flows.append(flow)
    return api.append_config(request)


def _new_flow(api, name, headers, device=True):
    """A flow built outside the config, as a caller does for append"""
    return _flow(api.config().flows, name, headers, device)


def _stacks(api):
    """{traffic item name: [header display names]} read from IxNetwork"""
    result = {}
    for item in api._ixnetwork.Traffic.TrafficItem.find():
        names = []
        for element in item.ConfigElement.find():
            names = [s.DisplayName for s in element.Stack.find()]
        result[item.Name] = names
    return result


def _has(stack, *needles):
    text = " | ".join(stack).lower()
    return all(n.lower() in text for n in needles)


def _lacks(stack, *needles):
    text = " | ".join(stack).lower()
    return not any(n.lower() in text for n in needles)


def test_append_device_flow_after_flowless_set_config(api, utils):
    """The issue's first case: set_config carried no flows. Was
    AttributeError: 'TrafficItem' object has no attribute '_flows_packet'"""
    config = _base_config(api, utils, devices=True)
    api.set_config(config)
    assert len(api._ixnetwork.Traffic.TrafficItem.find()) == 0

    _append(api, _new_flow(api, "f1", ["ethernet", "ipv4", "udp"]))

    stacks = _stacks(api)
    print("stacks: %s" % stacks)
    assert list(stacks) == ["f1"]
    assert _has(stacks["f1"], "ipv4", "udp")
    assert [f.name for f in api.snappi_config.flows] == ["f1"]


def test_append_device_flow_after_set_config_with_flows(api, utils):
    """The follow-up case: set_config carried flows. Was IndexError"""
    config = _base_config(api, utils, devices=True)
    _flow(config.flows, "seed", ["ethernet", "ipv4", "tcp"])
    api.set_config(config)

    _append(api, _new_flow(api, "appended", ["ethernet", "ipv4", "udp"]))

    stacks = _stacks(api)
    print("stacks: %s" % stacks)
    assert sorted(stacks) == ["appended", "seed"]
    assert _has(stacks["seed"], "tcp")
    # the appended flow has its own headers, not those of the seed flow
    assert _has(stacks["appended"], "udp")
    assert _lacks(stacks["appended"], "tcp")


def test_append_several_device_flows(api, utils):
    config = _base_config(api, utils, devices=True)
    _flow(config.flows, "seed", ["ethernet", "ipv4", "tcp"])
    api.set_config(config)

    _append(
        api,
        _new_flow(api, "a1", ["ethernet", "ipv4", "udp"]),
        _new_flow(api, "a2", ["ethernet", "ipv4", "icmp"]),
    )

    stacks = _stacks(api)
    print("stacks: %s" % stacks)
    assert sorted(stacks) == ["a1", "a2", "seed"]
    assert _has(stacks["a1"], "udp") and _lacks(stacks["a1"], "tcp", "icmp")
    assert _has(stacks["a2"], "icmp") and _lacks(stacks["a2"], "tcp", "udp")


def test_append_port_flows_use_their_own_headers(api, utils):
    """Port (raw) flows took the headers of set_config flow number
    <position in the appended list>"""
    config = _base_config(api, utils)
    _flow(
        config.flows,
        "seed1",
        ["ethernet", "vlan", "ipv4", "tcp"],
        device=False,
    )
    _flow(config.flows, "seed2", ["ethernet", "ipv6", "udp"], device=False)
    api.set_config(config)

    _append(
        api,
        _new_flow(api, "app1", ["ethernet", "ipv4"], device=False),
        _new_flow(api, "app2", ["ethernet", "ipv4", "icmp"], device=False),
    )

    stacks = _stacks(api)
    print("stacks: %s" % stacks)
    assert sorted(stacks) == ["app1", "app2", "seed1", "seed2"]
    assert _has(stacks["seed1"], "vlan", "tcp")
    assert _has(stacks["app1"], "ipv4")
    assert _lacks(stacks["app1"], "vlan", "tcp")
    assert _has(stacks["app2"], "icmp")
    assert _lacks(stacks["app2"], "ipv6", "udp")


def test_failed_append_leaves_config_alone_and_retry_works(api, utils):
    """A flow that cannot be built (it names a device that does not exist)
    must not stay in the client config, and the same flow name can be
    appended once it is fixed"""
    config = _base_config(api, utils, devices=True)
    _flow(config.flows, "seed", ["ethernet", "ipv4", "tcp"])
    api.set_config(config)

    bad = _new_flow(api, "f_bad", ["ethernet", "ipv4", "udp"])
    bad.tx_rx.device.tx_names = ["no_such_device"]
    for _ in range(2):
        with pytest.raises(Exception) as err:
            _append(api, bad)
        print("error: %s" % err.value)
        assert "already present" not in str(err.value)
        assert [f.name for f in api.snappi_config.flows] == ["seed"]
        assert sorted(_stacks(api)) == ["seed"]

    _append(api, _new_flow(api, "f_bad", ["ethernet", "ipv4", "udp"]))
    stacks = _stacks(api)
    assert sorted(stacks) == ["f_bad", "seed"]
    assert _has(stacks["f_bad"], "udp")


def test_duplicate_name_is_rejected_with_400(api, utils):
    config = _base_config(api, utils, devices=True)
    _flow(config.flows, "seed", ["ethernet", "ipv4", "tcp"])
    api.set_config(config)
    with pytest.raises(SnappiIxnException) as err:
        _append(api, _new_flow(api, "seed", ["ethernet", "ipv4", "udp"]))
    assert err.value.status_code == 400
    assert [f.name for f in api.snappi_config.flows] == ["seed"]
    assert sorted(_stacks(api)) == ["seed"]
