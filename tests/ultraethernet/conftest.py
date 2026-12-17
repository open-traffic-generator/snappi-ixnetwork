import re
import time

import snappi

import pytest


@pytest.fixture
def ue_b2b_config(api, utils):
    """Back-to-back tx/rx ports with a VLAN priority-3 port flow.
    No layer1 block: UE ports run at their native speed.
    """
    config = api.config()
    tx, rx = config.ports.port(
        name="tx", location=utils.settings.ports[0]
    ).port(name="rx", location=utils.settings.ports[1])
    config.options.port_options.location_preemption = True

    flow = config.flows.flow(name="ue_flow")[-1]
    flow.tx_rx.port.tx_name = tx.name
    flow.tx_rx.port.rx_names = [rx.name]
    flow.size.fixed = 512
    flow.rate.percentage = 1
    flow.duration.fixed_packets.packets = 100000
    flow.metrics.enable = True
    eth, vlan, ip = flow.packet.ethernet().vlan().ipv4()
    eth.src.value = "00:00:00:00:00:11"
    eth.dst.value = "00:00:00:00:00:22"
    vlan.priority.value = 3
    vlan.id.value = 100
    ip.src.value = "10.1.1.1"
    ip.dst.value = "10.1.1.2"
    return config


@pytest.fixture
def ue_ixn(api):
    """Returns a function that reads back /vport/ultraEthernet for a port"""

    def get(port_name):
        vport = api._vport.find(Name="^%s$" % re.escape(port_name))
        return vport.UltraEthernet.find()

    return get


@pytest.fixture
def ue_metrics(api):
    """Returns a function that fetches ultra_ethernet metrics rows"""

    def get(choice, port_names=None, column_names=None):
        request = api.metrics_request()
        request.ultra_ethernet.port_names = port_names or []
        request.ultra_ethernet.choice = choice
        if column_names:
            getattr(request.ultra_ethernet, choice).column_names = column_names
        return list(api.get_metrics(request).ultra_ethernet_metrics)

    return get


@pytest.fixture
def ue_control(api):
    """Returns a function that sets an ultra_ethernet control state"""

    def set_state(choice, **kwargs):
        cs = api.control_state()
        cs.choice = cs.ULTRA_ETHERNET
        cs.ultra_ethernet.choice = choice
        target = getattr(cs.ultra_ethernet, choice)
        for key, value in kwargs.items():
            setattr(target, key, value)
        return api.set_control_state(cs)

    return set_state


@pytest.fixture
def ue_llr_cbfc_rows(ue_metrics):
    """Returns a function that maps port name -> llr_cbfc metric row"""

    def get(column_names=None):
        rows = ue_metrics("llr_cbfc_stat", column_names=column_names)
        return {row.port_name: row for row in rows}

    return get


@pytest.fixture
def ue_ports_config(api, utils):
    """tx/rx ports only; tests add their own ultra_ethernet and flows"""
    config = api.config()
    config.ports.port(name="tx", location=utils.settings.ports[0]).port(
        name="rx", location=utils.settings.ports[1]
    )
    config.options.port_options.location_preemption = True
    return config


# UE test ports run at 800G; used to size fixed packet counts
LINE_RATE_BPS = 800e9


def add_flow(
    config,
    name,
    tx="tx",
    rx="rx",
    size=1518,
    rate=1,
    packets=None,
    seconds=None,
    pcp=None,
    dei=None,
    dscp=None,
    ipv6=False,
    llr_eligible=None,
    cbfc_vc=None,
):
    """Port flow Ethernet[/VLAN]/IPv4|IPv6. `size` is an int or a
    (start, end, step) increment; no packets/seconds means continuous.
    `seconds` is converted to a fixed packet count: fixed-duration flows
    report a few frames as lost when IxNetwork stops them, even without UE.
    `cbfc_vc` is "auto", "none" or an int for a manual VC id.
    """
    flow = config.flows.flow(name=name)[-1]
    flow.tx_rx.port.tx_name = tx
    flow.tx_rx.port.rx_names = [rx]
    if isinstance(size, tuple):
        flow.size.increment.start, flow.size.increment.end = size[0], size[1]
        flow.size.increment.step = size[2]
    else:
        flow.size.fixed = size
    flow.rate.percentage = rate
    if seconds is not None:
        avg_size = (
            (size[0] + size[1]) / 2.0 if isinstance(size, tuple) else size
        )
        pps = LINE_RATE_BPS * rate / 100.0 / ((avg_size + 20) * 8)
        packets = int(pps * seconds)
    if packets is not None:
        flow.duration.fixed_packets.packets = packets
    else:
        flow.duration.continuous
    flow.metrics.enable = True
    eth = flow.packet.ethernet()[-1]
    eth.src.value = "00:00:00:00:00:11" if tx == "tx" else "00:00:00:00:00:22"
    eth.dst.value = "00:00:00:00:00:22" if tx == "tx" else "00:00:00:00:00:11"
    if pcp is not None or dei is not None:
        vlan = flow.packet.vlan()[-1]
        vlan.id.value = 100
        vlan.priority.value = pcp or 0
        vlan.cfi.value = dei or 0
    if ipv6:
        ip = flow.packet.ipv6()[-1]
        ip.src.value, ip.dst.value = "2001::1", "2001::2"
        if dscp is not None:
            ip.traffic_class.value = dscp << 2
    else:
        ip = flow.packet.ipv4()[-1]
        ip.src.value, ip.dst.value = "10.1.1.1", "10.1.1.2"
        if dscp is not None:
            ip.priority.dscp.phb.value = dscp
    if llr_eligible is not None:
        flow.ultra_ethernet.llr_eligible = llr_eligible
    if cbfc_vc is not None:
        if isinstance(cbfc_vc, int):
            flow.ultra_ethernet.cbfc_vc.manual.vc_id = cbfc_vc
        else:
            flow.ultra_ethernet.cbfc_vc.choice = cbfc_vc
    return flow


@pytest.fixture
def ue_flow():
    return add_flow


class Traffic(object):
    def __init__(self, api, utils):
        self._api = api
        self._utils = utils

    def _transmit(self, state):
        cs = self._api.control_state()
        cs.choice = cs.TRAFFIC
        cs.traffic.choice = cs.traffic.FLOW_TRANSMIT
        cs.traffic.flow_transmit.state = state
        self._api.set_control_state(cs)

    def start(self):
        self._transmit("start")

    def _wait_flows_settled(self, timeout):
        """wait until every flow reports stopped and its counters are stable;
        LLR back-pressure can make a running flow briefly report stopped"""
        end = time.time() + timeout
        previous = None
        while time.time() < end:
            flows = self.flows()
            counts = {n: (f.frames_tx, f.frames_rx) for n, f in flows.items()}
            if all(f.transmit == "stopped" for f in flows.values()):
                if counts == previous:
                    return
                previous = counts
            else:
                previous = None
            time.sleep(2)
        raise Exception(
            "traffic did not settle in %d seconds: %s"
            % (
                timeout,
                {
                    n: (f.transmit, c)
                    for n, (f, c) in (
                        (n, (flows[n], counts[n])) for n in flows
                    )
                },
            )
        )

    def _wait_traffic_stopped(self, timeout=60):
        # set_config refuses to run while the IxNetwork traffic state is
        # started, which can stay set after fixed-size flows have completed
        end = time.time() + timeout
        while self._api._traffic.State == "started":
            if time.time() > end:
                raise Exception("traffic state still started")
            time.sleep(1)

    def stop(self, timeout=60):
        self._transmit("stop")
        self._wait_flows_settled(timeout)
        self._wait_traffic_stopped()

    def wait(self, timeout=180):
        """wait until started fixed-size traffic has completed"""
        self._wait_flows_settled(timeout)
        self._transmit("stop")
        self._wait_traffic_stopped()

    def run(self, timeout=180):
        """start fixed-size traffic and wait until it has completed"""
        self.start()
        time.sleep(2)
        self.wait(timeout)

    def flows(self):
        request = self._api.metrics_request()
        request.flow
        return {f.name: f for f in self._api.get_metrics(request).flow_metrics}

    def assert_no_loss(self, allow_duplicates=False):
        for name, flow in self.flows().items():
            assert flow.frames_tx > 0, name
            if allow_duplicates:
                assert flow.frames_rx >= flow.frames_tx, name
            else:
                assert flow.frames_rx == flow.frames_tx, name

    def link(self, port_names, state):
        cs = self._api.control_state()
        cs.choice = cs.PORT
        cs.port.choice = cs.port.LINK
        cs.port.link.port_names = port_names
        cs.port.link.state = state
        self._api.set_control_state(cs)


@pytest.fixture
def ue_traffic(api, utils):
    return Traffic(api, utils)


@pytest.fixture
def ue_counters(ue_metrics):
    """Returns a function giving {port: {counter: value}} from llr_cbfc_stat.
    LLR/CBFC counters are cumulative, so tests compare snapshots.
    """
    fields = [
        k for k in snappi.UltraEthernetLlrCbfcMetric._TYPES if k != "port_name"
    ]

    def get():
        rows = ue_metrics("llr_cbfc_stat")
        return {
            row.port_name: {
                f: row.get(f) for f in fields if row.get(f) is not None
            }
            for row in rows
        }

    return get


# traffic start clears the port and UE counters (ClearPortsAndTrafficStats),
# so counters read after Traffic.run() cover that run only
ZERO = {"tx": {}, "rx": {}}


def delta(after, before, port, counter):
    return after[port].get(counter, 0) - before[port].get(counter, 0)


@pytest.fixture
def ue_vc_rows(ue_metrics):
    """Returns a function giving {(port, vc_id): row} for a VC metric choice"""

    def get(choice, port_names=None):
        return {
            (row.port_name, row.vc_id): row
            for row in ue_metrics(choice, port_names=port_names)
        }

    return get


@pytest.fixture
def ue_delta():
    return delta
