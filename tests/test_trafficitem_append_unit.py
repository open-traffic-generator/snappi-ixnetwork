"""Pure unit tests for TrafficItem.append_configs (issue #685).

No IxNetwork server is needed. The calls that talk to the chassis are
replaced with recorders, what is asserted is what append_configs does with
the client config, the packet headers, the traffic index and the latency
state around them.
"""

import pytest
import snappi

from snappi_ixnetwork.exceptions import SnappiIxnException
from snappi_ixnetwork.trafficitem import TrafficItem


class _Found(list):
    """Result of TrafficItem.find(): list like, remove() is recorded"""

    def __init__(self, items, removed, name):
        super(_Found, self).__init__(items)
        self._removed = removed
        self._name = name

    def remove(self):
        self._removed.append(self._name)

    def refresh(self):
        pass


class _TrafficItems(object):
    def __init__(self, chassis):
        self._chassis = chassis
        self.removed = []

    def find(self, Name=None):
        if Name is None:
            return _Found(self._chassis, self.removed, None)
        name = Name.strip("^$")
        return _Found(
            [i for i in self._chassis if i["name"] == name],
            self.removed,
            name,
        )


class _Traffic(object):
    State = "stopped"

    def __init__(self, chassis):
        self.TrafficItem = _TrafficItems(chassis)


class _Ixnetwork(object):
    def __init__(self, chassis):
        self.Traffic = _Traffic(chassis)


class _Connection(object):
    def __init__(self, chassis):
        self._chassis = chassis

    def _execute(self, url, payload):
        return [{"trafficItem": self._chassis}]


class _Assistant(object):
    def __init__(self, chassis):
        self._ixnetwork = type("I", (), {})()
        self._ixnetwork._connection = _Connection(chassis)


class _Api(object):
    def __init__(self, config, chassis):
        self._config = config
        self._ixnetwork = _Ixnetwork(chassis)
        self.assistant = _Assistant(chassis)
        self._port_compaction = False

    @property
    def snappi_config(self):
        return self._config

    def special_char(self, name):
        return name

    def info(self, message):
        pass


def _kind(header):
    """Ethernet, Ipv4... from the snappi class name (FlowEthernet...)"""
    return type(header).__name__.replace("Flow", "", 1)


def _flow(config, name, headers=("ethernet", "ipv4"), mode="device", **kw):
    flow = config.flows.flow(name=name)[-1]
    packet = flow.packet
    for header in headers:
        getattr(packet, header)()
    if mode == "device":
        flow.tx_rx.device.tx_names = ["tx_ipv4"]
        flow.tx_rx.device.rx_names = ["rx_ipv4"]
    else:
        flow.tx_rx.port.tx_name = "p1"
        flow.tx_rx.port.rx_name = "p2"
    if kw.get("latency"):
        flow.metrics.enable = True
        flow.metrics.latency.enable = True
    return flow


def _chassis_item(name):
    return {
        "name": name,
        "xpath": "/traffic/trafficItem[%s]" % name,
        "configElement": [
            {"xpath": "/traffic/trafficItem[%s]/ce[1]" % name, "stack": []}
        ],
        "highLevelStream": [{}],
    }


class _Recorder(object):
    """What the patched chassis calls saw"""

    def __init__(self):
        self.packets = []
        self.config_flows_seen = None
        self.imports = 0


def _traffic_item(monkeypatch, set_config_flows, fail=None):
    """A TrafficItem as it is after set_config carried
    ``set_config_flows`` (names), with the chassis calls replaced."""
    config = snappi.Api().config()
    for name in set_config_flows:
        _flow(config, name, headers=("ethernet", "vlan", "ipv4", "tcp"))
    chassis = [_chassis_item(n) for n in set_config_flows]
    api = _Api(config, chassis)
    ti = TrafficItem(api)
    ti._config = config
    ti.copy_flow_packet(config)
    ti.traffic_index = len(chassis) + 1
    rec = _Recorder()

    def append_flows_config(appcgfs):
        # get_device_info reads the device names from config.flows, so the
        # appended flows have to be in it by now
        rec.config_flows_seen = _names(api._config)
        # as the real one: one chassis item and one index step per flow
        for flow in appcgfs:
            chassis.append(_chassis_item(flow.name))
            ti.traffic_index += 1
        return {"xpath": "/traffic", "trafficItem": []}

    def configure_packet(stack, packet):
        rec.packets.append([_kind(h) for h in packet])
        if fail == "packet":
            raise Exception("configure packet failed")
        return []

    monkeypatch.setattr(ti, "_append_flows_config", append_flows_config)
    monkeypatch.setattr(ti, "_configure_packet", configure_packet)
    monkeypatch.setattr(
        ti, "_get_search_payload", lambda *a, **k: ("url", "payload")
    )
    monkeypatch.setattr(
        ti, "_importconfig", lambda imports: setattr(rec, "imports", 1)
    )
    for name in (
        "_configure_size",
        "_configure_rate",
        "_configure_payload",
        "_configure_duration",
        "_configure_options",
        "_configure_latency",
    ):
        monkeypatch.setattr(ti, name, lambda *a, **k: None)
    monkeypatch.setattr(
        ti, "_configure_tracking", lambda item: {"tracking": []}
    )
    return ti, api, rec


def _append(ti, config, *flows):
    """Append flows built on the client config (not yet part of it)"""
    request = snappi.Api().config_append()
    entry = request.config_append_list.add()
    for flow in flows:
        entry.flows.append(flow)
    ti.append_configs(request)


def _new_flow(name, headers=("ethernet", "ipv4"), mode="device", **kw):
    """A flow that is not in the config, as a caller builds it for append"""
    scratch = snappi.Api().config()
    return _flow(scratch, name, headers=headers, mode=mode, **kw)


def _names(config):
    return [f.name for f in config.flows]


# ----------------------------------------------------------------------
# the index space bug
# ----------------------------------------------------------------------
def test_flows_packet_exists_before_any_config():
    """_flows_packet is not created by config() only: append after a
    set_config without flows used to raise AttributeError"""
    ti = TrafficItem(_Api(snappi.Api().config(), []))
    assert ti._flows_packet == []


def test_append_device_flow_after_flowless_set_config(monkeypatch):
    ti, api, rec = _traffic_item(monkeypatch, [])
    assert ti._flows_packet == []
    _append(ti, api._config, _new_flow("f1"))
    assert rec.packets == [["Ethernet", "Ipv4"]]
    assert _names(api._config) == ["f1"]


def test_append_device_flow_after_set_config_with_flows(monkeypatch):
    """It used to raise IndexError: the chassis offset indexed a list that
    only holds the set_config flows"""
    ti, api, rec = _traffic_item(monkeypatch, ["a", "b"])
    _append(ti, api._config, _new_flow("c", headers=("ethernet", "ipv4")))
    # the appended flow's own headers, not those of set_config flow "a"
    # (ethernet, vlan, ipv4, tcp)
    assert rec.packets == [["Ethernet", "Ipv4"]]
    assert _names(api._config) == ["a", "b", "c"]


def test_append_several_flows_each_gets_its_own_headers(monkeypatch):
    ti, api, rec = _traffic_item(monkeypatch, ["a"])
    _append(
        ti,
        api._config,
        _new_flow("b", headers=("ethernet", "ipv6")),
        _new_flow("c", headers=("ethernet", "ipv4", "udp")),
    )
    assert rec.packets == [["Ethernet", "Ipv6"], ["Ethernet", "Ipv4", "Udp"]]


def test_append_does_not_touch_flows_packet(monkeypatch):
    ti, api, _ = _traffic_item(monkeypatch, ["a", "b"])
    before = list(ti._flows_packet)
    _append(ti, api._config, _new_flow("c"))
    assert ti._flows_packet == before


def test_append_port_flow_uses_its_own_headers(monkeypatch):
    """_append_flows_config built a port (raw) flow from
    _flows_packet[position in the appended list], i.e. from another flow of
    set_config, or raised IndexError past the end"""
    config = snappi.Api().config()
    _flow(
        config, "a", headers=("ethernet", "vlan", "ipv4", "tcp"), mode="port"
    )
    api = _Api(config, [_chassis_item("a")])
    ti = TrafficItem(api)
    ti._config = config
    ti.copy_flow_packet(config)
    ti.traffic_index = 2
    seen = []
    monkeypatch.setattr(ti, "get_ports_encap", lambda c: {})
    monkeypatch.setattr(ti, "get_device_info", lambda c: {})
    monkeypatch.setattr(ti, "_get_port_endpoints", lambda *a: ([], []))
    monkeypatch.setattr(
        ti,
        "config_raw_stack",
        lambda xpath, packet: seen.append([_kind(h) for h in packet]) or [],
    )
    flows = [
        _new_flow("b", headers=("ethernet", "ipv4"), mode="port"),
        _new_flow("c", headers=("ethernet", "ipv6"), mode="port"),
    ]
    ti._append_flows_config(flows)
    assert seen == [["Ethernet", "Ipv4"], ["Ethernet", "Ipv6"]]
    assert ti.traffic_index == 4


def test_flowless_config_clears_packets_and_latency(monkeypatch):
    ti, api, _ = _traffic_item(monkeypatch, ["a"])
    ti.flows_has_latency = ["a"]
    ti.latency_mode = "store_forward"
    monkeypatch.setattr(ti, "remove_ixn_traffic", lambda: None)
    api._config.flows.clear()
    ti.config()
    assert ti._flows_packet == []
    assert ti.flows_has_latency == []
    assert ti.latency_mode is None


# ----------------------------------------------------------------------
# a failed append changes nothing
# ----------------------------------------------------------------------
def test_failed_append_leaves_config_and_counters(monkeypatch):
    ti, api, rec = _traffic_item(monkeypatch, ["a"], fail="packet")
    chassis_before = len(api._ixnetwork.Traffic.TrafficItem._chassis)
    with pytest.raises(Exception, match="configure packet failed"):
        _append(ti, api._config, _new_flow("c"))
    assert _names(api._config) == ["a"]
    assert ti.traffic_index == 2
    assert api._ixnetwork.Traffic.TrafficItem.removed == ["c"]
    assert chassis_before == 1


def test_retry_after_failed_append_reports_the_real_error(monkeypatch):
    """The second attempt used to fail with a false "already present"
    because the first one had put the flow in the config"""
    ti, api, rec = _traffic_item(monkeypatch, ["a"], fail="packet")
    flow = _new_flow("c")
    for _ in range(2):
        with pytest.raises(Exception) as err:
            _append(ti, api._config, flow)
        assert "already present" not in str(err.value)
        assert "configure packet failed" in str(err.value)


def test_append_works_after_a_failed_one(monkeypatch):
    ti, api, rec = _traffic_item(monkeypatch, ["a"], fail="packet")
    flow = _new_flow("c")
    with pytest.raises(Exception):
        _append(ti, api._config, flow)
    monkeypatch.setattr(
        ti,
        "_configure_packet",
        lambda stack, packet: rec.packets.append(len(packet)) or [],
    )
    _append(ti, api._config, flow)
    assert _names(api._config) == ["a", "c"]
    assert ti.traffic_index == 3


def test_failed_append_restores_latency_state(monkeypatch):
    ti, api, _ = _traffic_item(monkeypatch, ["a"], fail="packet")
    ti.flows_has_latency = ["a"]
    ti.latency_mode = "store_forward"
    with pytest.raises(Exception):
        _append(ti, api._config, _new_flow("c", latency=True))
    assert ti.flows_has_latency == ["a"]
    assert ti.latency_mode == "store_forward"


def test_duplicate_name_is_rejected_without_changing_config(monkeypatch):
    ti, api, rec = _traffic_item(monkeypatch, ["a"])
    with pytest.raises(SnappiIxnException) as err:
        _append(ti, api._config, _new_flow("a"))
    assert err.value.status_code == 400
    assert "flow a is already present" in str(err.value)
    assert _names(api._config) == ["a"]
    assert rec.packets == []


def test_duplicate_name_inside_one_request_is_rejected(monkeypatch):
    ti, api, rec = _traffic_item(monkeypatch, [])
    with pytest.raises(SnappiIxnException) as err:
        _append(ti, api._config, _new_flow("x"), _new_flow("x"))
    assert err.value.status_code == 400
    assert _names(api._config) == []
    assert rec.packets == []


def test_validation_does_not_add_flows(monkeypatch):
    ti, api, _ = _traffic_item(monkeypatch, ["a"])
    request = snappi.Api().config_append()
    request.config_append_list.add().flows.append(_new_flow("c"))
    ti._validate_append_flows_config(request.config_append_list[0])
    assert _names(api._config) == ["a"]


# ----------------------------------------------------------------------
# latency state of the flows already configured
# ----------------------------------------------------------------------
def test_append_keeps_latency_state_of_existing_flows(monkeypatch):
    """Append reset the lists and latency_mode: the existing flows lost
    latency, and _configure_latency switched it off on the chassis"""
    ti, api, _ = _traffic_item(monkeypatch, ["a"])
    ti.flows_has_latency = ["a"]
    ti.flows_has_timestamp = ["a"]
    ti.flows_has_loss = ["a"]
    ti.latency_mode = "store_forward"
    _append(ti, api._config, _new_flow("c"))
    assert ti.flows_has_latency == ["a"]
    assert ti.flows_has_timestamp == ["a"]
    assert ti.flows_has_loss == ["a"]
    assert ti.latency_mode == "store_forward"


def test_append_adds_latency_of_the_new_flow(monkeypatch):
    ti, api, _ = _traffic_item(monkeypatch, ["a"])
    ti.flows_has_latency = ["a"]
    ti.latency_mode = "store_forward"
    _append(ti, api._config, _new_flow("c", latency=True))
    assert ti.flows_has_latency == ["a", "c"]


def test_second_entry_failing_keeps_the_first(monkeypatch):
    ti, api, rec = _traffic_item(monkeypatch, ["a"])
    request = snappi.Api().config_append()
    request.config_append_list.add().flows.append(_new_flow("b"))
    request.config_append_list.add().flows.append(_new_flow("a"))
    with pytest.raises(SnappiIxnException):
        ti.append_configs(request)
    assert _names(api._config) == ["a", "b"]


def test_appended_flows_are_in_the_config_when_endpoints_are_built(
    monkeypatch,
):
    """get_device_info(config) takes the endpoint device names from
    config.flows: appending a device flow raised KeyError on the chassis when
    the flow joined the config only after _append_flows_config"""
    ti, api, rec = _traffic_item(monkeypatch, ["a"])
    _append(ti, api._config, _new_flow("c"))
    assert rec.config_flows_seen == ["a", "c"]
