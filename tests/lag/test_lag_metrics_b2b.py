"""LAG and LACP metrics on hardware, back to back.

  port 1 -- lagA (lacp) ======== lagB (lacp) -- port 2

One member port per LAG, LACP between them. A device sits on each LAG so
protocols start with ``protocol.all``. Checks get_metrics ``lag`` and
``lacp`` (docs/LAG_METRICS.md).

Set SNAPPI_NO_LAYER1=1 to leave the layer1 (speed) block out when the ports
are already at speed and the chassis resource groups cannot be mapped.
"""

import os

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("GITHUB_ACTIONS") == "true",
    reason="needs a chassis",
)


def _config(b2b_raw_config):
    config = b2b_raw_config
    config.flows.clear()
    config.captures.clear()
    if os.environ.get("SNAPPI_NO_LAYER1") == "1":
        config.layer1.clear()
    ports = list(config.ports)
    for n, port in enumerate(ports, start=1):
        lag = config.lags.add()
        lag.name = "lag%s" % "AB"[n - 1]
        lag.protocol.choice = "lacp"
        lag.protocol.lacp.actor_system_id = "00:00:00:00:00:0%d" % n
        lag.protocol.lacp.actor_key = n
        lag_port = lag.ports.add()
        lag_port.port_name = port.name
        lag_port.ethernet.name = "lag_eth%d" % n
        lag_port.ethernet.mac = "00:11:00:00:00:0%d" % n
        lag_port.lacp.actor_port_number = 1
        lag_port.lacp.actor_port_priority = 1
        lag_port.lacp.actor_activity = "active"
        device = config.devices.add()
        device.name = "dev%d" % n
        eth = device.ethernets.add()
        eth.name = "dev_eth%d" % n
        eth.mac = "00:00:00:00:00:1%d" % n
        eth.connection.choice = "lag_name"
        eth.connection.lag_name = lag.name
        ip = eth.ipv4_addresses.add()
        ip.name = "ip%d" % n
        ip.address = "10.1.1.%d" % n
        ip.gateway = "10.1.1.%d" % (3 - n)
    return config


def _lag_rows(api, **kw):
    req = api.metrics_request()
    req.lag.lag_names = kw.get("lag_names", [])
    req.lag.column_names = kw.get("column_names", [])
    return list(api.get_metrics(req).lag_metrics)


def _lacp_rows(api, **kw):
    req = api.metrics_request()
    req.lacp.lag_names = kw.get("lag_names", [])
    req.lacp.column_names = kw.get("column_names", [])
    return list(api.get_metrics(req).lacp_metrics)


def test_lag_and_lacp_metrics_b2b(api, b2b_raw_config, utils):
    config = _config(b2b_raw_config)
    api.set_config(api.config())
    api.set_config(config)
    cs = api.control_state()
    cs.protocol.all.state = cs.protocol.all.START
    api.set_control_state(cs)

    utils.wait_for(
        lambda: [r.oper_status for r in _lag_rows(api)] == ["up", "up"],
        "both LAGs to be up",
        timeout_seconds=90,
    )

    rows = _lag_rows(api)
    for r in rows:
        print("lag %s" % r.serialize("dict"))
    assert [r.name for r in rows] == ["lagA", "lagB"]
    assert all(r.member_ports_up == 1 for r in rows)
    # LACPDUs alone put frames on the member ports
    assert all(int(r.frames_tx) > 0 and int(r.frames_rx) > 0 for r in rows)

    only_b = _lag_rows(api, lag_names=["lagB"])
    assert [r.name for r in only_b] == ["lagB"]
    status = _lag_rows(api, column_names=["oper_status"])
    assert [r.serialize("dict") for r in status] == [
        {"name": "lagA", "oper_status": "up"},
        {"name": "lagB", "oper_status": "up"},
    ]

    lacp = _lacp_rows(api)
    for r in lacp:
        print("lacp %s" % r.serialize("dict"))
    assert [(r.lag_name, r.lag_member_port_name) for r in lacp] == [
        ("lagA", config.ports[0].name),
        ("lagB", config.ports[1].name),
    ]
    for r in lacp:
        assert r.synchronization == "in_sync"
        assert r.collecting is True and r.distributing is True
        assert r.aggregatable is True
        assert r.activity == "active"
    # each side sees the other as its partner
    assert lacp[0].partner_id == lacp[1].system_id
    assert lacp[1].partner_id == lacp[0].system_id
    assert lacp[0].partner_key == lacp[1].oper_key
