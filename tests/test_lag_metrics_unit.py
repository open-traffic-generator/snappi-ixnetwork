"""Hardware-free unit tests for LAG and LACP metrics (get_metrics with
``lag`` and ``lacp``).

The statistics view rows are the ones read from a chassis (column names and
a real ``LACP Drill Down`` row), see docs/LAG_METRICS.md.
"""

from unittest.mock import MagicMock, patch

import pytest
import snappi

import snappi_ixnetwork
from snappi_ixnetwork.lag_metrics import LagMetrics


def _config(protocol="lacp", members=("p1", "p2"), name="lagA"):
    config = snappi.Api().config()
    lag = config.lags.add()
    lag.name = name
    lag.protocol.choice = protocol
    for port in members:
        lag.ports.add().port_name = port
    return config, lag


def _session(lag="lagA", number="1", status="Aggregated", **kw):
    """A row of the LACP Drill Down view (real column names and values)."""
    row = {
        "Topology": "Topology %s" % lag,
        "Port": lag,
        "Protocol": "LACP %s" % number,
        "Device#": number,
        "Actor System Id": "00:00:00:00:00:01",
        "Actor Port Number": "1",
        "Actor Operational Key": "1",
        "Actor Lacp Activity": "Active",
        "Actor LACPDU Timeout": "Long",
        "Actor Aggregation Enabled": "Aggregatable",
        "Actor Synchronized Flag": "IN SYNC",
        "Actor Collecting Flag": "Enabled",
        "Actor Distributing Flag": "Enabled",
        "Link Aggregation Status": status,
        "Partner System Id": "00:00:00:00:00:02",
        "Partner Port Number": "1",
        "Partner Operational Key": "2",
    }
    row.update(kw)
    return row


def _stats(frames_tx, frames_rx, bytes_tx=0, bytes_rx=0):
    return {
        "Frames Tx.": frames_tx,
        "Valid Frames Rx.": frames_rx,
        "Bytes Tx.": bytes_tx,
        "Bytes Rx.": bytes_rx,
        "Frames Tx. Rate": "1.5",
        "Valid Frames Rx. Rate": "2.5",
        "Bytes Tx. Rate": "10",
        "Bytes Rx. Rate": "20",
    }


# ----------------------------------------------------------------------
# lag rows
# ----------------------------------------------------------------------


def test_lag_row_counts_aggregated_members_and_sums_counters():
    _, lag = _config()
    sessions = [
        _session(number="1"),
        _session(number="2", status="Not aggregated"),
    ]
    stats = {"p1": _stats("100", "90", "1,000", "900"), "p2": _stats(50, 40)}
    row = LagMetrics.lag_row(lag, sessions, stats, [])
    assert row["name"] == "lagA"
    assert row["member_ports_up"] == 1
    assert row["oper_status"] == "up"
    assert row["frames_tx"] == 150
    assert row["frames_rx"] == 130
    assert row["bytes_tx"] == 1000
    assert row["bytes_rx"] == 900
    assert row["frames_tx_rate"] == 3.0
    assert row["bytes_rx_rate"] == 40.0


def test_lag_row_down_when_no_member_aggregated():
    _, lag = _config()
    row = LagMetrics.lag_row(lag, [_session(status="Not aggregated")], {}, [])
    assert row["oper_status"] == "down"
    assert row["member_ports_up"] == 0
    assert row["frames_tx"] == 0


def test_lag_row_without_sessions_is_down_with_zero_members_up():
    _, lag = _config()
    row = LagMetrics.lag_row(lag, [], {}, [])
    assert (row["oper_status"], row["member_ports_up"]) == ("down", 0)


def test_lag_row_without_protocol_uses_link_state():
    _, lag = _config(protocol=None)
    row = LagMetrics.lag_row(lag, None, {}, [], link_up=2)
    assert (row["oper_status"], row["member_ports_up"]) == ("up", 2)


def test_lag_row_returns_only_requested_columns():
    _, lag = _config()
    row = LagMetrics.lag_row(
        lag, [_session()], {"p1": _stats(5, 6)}, ["oper_status", "frames_tx"]
    )
    assert sorted(row) == ["frames_tx", "name", "oper_status"]


def test_lag_row_missing_member_statistics_count_as_zero():
    _, lag = _config()
    row = LagMetrics.lag_row(lag, [_session()], {"p1": _stats(7, 8)}, [])
    assert (row["frames_tx"], row["frames_rx"]) == (7, 8)


def test_lag_row_is_valid_for_the_model():
    config, lag = _config()
    row = LagMetrics.lag_row(lag, [_session()], {"p1": _stats(1, 2)}, [])
    response = snappi.Api().metrics_response()
    response.lag_metrics.deserialize([row])
    assert response.lag_metrics[0].oper_status == "up"


# ----------------------------------------------------------------------
# lacp rows
# ----------------------------------------------------------------------


def test_lacp_row_maps_the_real_drill_down_row():
    _, lag = _config()
    rows = LagMetrics.lacp_rows(
        lag,
        [
            _session(number="1"),
            _session(number="2", **{"Actor Port Number": "2"}),
        ],
        {
            "p1": {
                "LACPDU Tx": "10",
                "LACPDU Rx": "9",
                "LACPDU Malformed Rx": "1",
            }
        },
        [],
        [],
    )
    assert [r["lag_member_port_name"] for r in rows] == ["p1", "p2"]
    first = rows[0]
    assert first["lag_name"] == "lagA"
    assert first["system_id"] == "00:00:00:00:00:01"
    assert first["port_num"] == 1
    assert first["oper_key"] == 1
    assert first["activity"] == "active"
    assert first["timeout"] == "long"
    assert first["aggregatable"] is True
    assert first["synchronization"] == "in_sync"
    assert first["collecting"] is True
    assert first["distributing"] is True
    assert first["partner_id"] == "00:00:00:00:00:02"
    assert first["partner_key"] == 2
    assert first["partner_port_num"] == 1
    assert (first["lacp_packets_tx"], first["lacp_packets_rx"]) == (10, 9)
    assert first["lacp_rx_errors"] == 1
    assert rows[1]["port_num"] == 2
    assert rows[1]["lacp_packets_tx"] == 0


def test_lacp_row_flags_out_of_sync_and_disabled():
    _, lag = _config()
    rows = LagMetrics.lacp_rows(
        lag,
        [
            _session(
                **{
                    "Actor Synchronized Flag": "OUT OF SYNC",
                    "Actor Collecting Flag": "Disabled",
                    "Actor Distributing Flag": "Disabled",
                    "Actor Lacp Activity": "Passive",
                    "Actor LACPDU Timeout": "Short",
                    "Actor Aggregation Enabled": "Individual",
                }
            )
        ],
        {},
        [],
        [],
    )
    row = rows[0]
    assert row["synchronization"] == "out_sync"
    assert row["collecting"] is False
    assert row["distributing"] is False
    assert row["activity"] == "passive"
    assert row["timeout"] == "short"
    assert row["aggregatable"] is False


def test_lacp_rows_filter_by_member_name_and_skip_unknown_sessions():
    _, lag = _config()
    sessions = [
        _session(number="1"),
        _session(number="2"),
        _session(number="9"),
    ]
    rows = LagMetrics.lacp_rows(lag, sessions, {}, [], ["p2"])
    assert [r["lag_member_port_name"] for r in rows] == ["p2"]
    rows = LagMetrics.lacp_rows(lag, sessions, {}, [], [])
    assert [r["lag_member_port_name"] for r in rows] == ["p1", "p2"]


def test_lacp_rows_only_requested_columns():
    _, lag = _config()
    rows = LagMetrics.lacp_rows(
        lag, [_session()], {}, ["collecting", "port_num"], []
    )
    assert sorted(rows[0]) == [
        "collecting",
        "lag_member_port_name",
        "lag_name",
        "port_num",
    ]


def test_lacp_rows_are_valid_for_the_model():
    _, lag = _config()
    rows = LagMetrics.lacp_rows(lag, [_session()], {}, [], [])
    response = snappi.Api().metrics_response()
    response.lacp_metrics.deserialize(rows)
    assert response.lacp_metrics[0].activity == "active"


# ----------------------------------------------------------------------
# request handling with the views mocked
# ----------------------------------------------------------------------


def _metrics(config, views, stats=None):
    api = MagicMock()
    api.snappi_config = config
    metrics = LagMetrics(api)
    metrics._view_rows = MagicMock(side_effect=lambda cap: views.get(cap, []))
    metrics._port_stats = MagicMock(return_value=stats or {})
    metrics._link_up_ports = MagicMock(return_value=1)
    return metrics


def test_results_uses_the_view_of_the_lag_protocol():
    config, lacp_lag = _config("lacp", ("p1",), "lagA")
    static = config.lags.add()
    static.name = "lagB"
    static.protocol.choice = "static"
    static.ports.add().port_name = "p2"
    views = {
        "LACP Drill Down": [_session("lagA", "1")],
        "Static LAG Drill Down": [
            {
                "Port": "lagB",
                "Device#": "1",
                "Link Aggregation Status": "Aggregated",
            }
        ],
    }
    metrics = _metrics(config, views)
    request = snappi.Api().metrics_request()
    request.lag.column_names = ["oper_status", "member_ports_up"]
    rows = metrics.results(request.lag)
    assert rows == [
        {"name": "lagA", "member_ports_up": 1, "oper_status": "up"},
        {"name": "lagB", "member_ports_up": 1, "oper_status": "up"},
    ]


def test_results_filters_lags_by_name():
    config, _ = _config()
    metrics = _metrics(config, {"LACP Drill Down": [_session()]})
    request = snappi.Api().metrics_request()
    request.lag.lag_names = ["other"]
    assert metrics.results(request.lag) == []
    request.lag.lag_names = ["lagA"]
    assert [r["name"] for r in metrics.results(request.lag)] == ["lagA"]


def test_results_reads_port_statistics_only_when_counters_are_asked():
    config, _ = _config()
    metrics = _metrics(config, {"LACP Drill Down": [_session()]})
    request = snappi.Api().metrics_request()
    request.lag.column_names = ["oper_status"]
    metrics.results(request.lag)
    metrics._port_stats.assert_not_called()
    request.lag.column_names = ["frames_tx"]
    metrics.results(request.lag)
    metrics._port_stats.assert_called_once()


def test_results_reads_each_view_once():
    config, _ = _config()
    config.lags.add().name = "lagC"
    config.lags[1].protocol.choice = "lacp"
    config.lags[1].ports.add().port_name = "p9"
    metrics = _metrics(config, {"LACP Drill Down": [_session("lagA")]})
    request = snappi.Api().metrics_request()
    request.lag.column_names = ["oper_status"]
    rows = metrics.results(request.lag)
    assert [r["oper_status"] for r in rows] == ["up", "down"]
    assert metrics._view_rows.call_count == 1


def test_lag_without_protocol_falls_back_to_link_state():
    config, lag = _config()
    metrics = _metrics(config, {})
    # snappi always has a protocol choice, force the case lag.py also guards
    metrics._protocol = lambda lag: None
    request = snappi.Api().metrics_request()
    request.lag.column_names = ["oper_status", "member_ports_up"]
    rows = metrics.results(request.lag)
    assert rows == [
        {"name": "lagA", "member_ports_up": 1, "oper_status": "up"}
    ]


def test_lacp_results_only_for_lacp_lags_and_joins_counters():
    config, _ = _config("lacp", ("p1", "p2"), "lagA")
    static = config.lags.add()
    static.name = "lagB"
    static.protocol.choice = "static"
    static.ports.add().port_name = "p3"
    views = {
        "LACP Drill Down": [_session("lagA", "1"), _session("lagA", "2")],
        "LACP Per LAG Member Port": [
            {
                "Physical Port": "p2",
                "LACPDU Tx": "5",
                "LACPDU Rx": "4",
                "LACPDU Malformed Rx": "0",
            }
        ],
    }
    metrics = _metrics(config, views)
    request = snappi.Api().metrics_request()
    rows = metrics.lacp_results(request.lacp)
    assert [(r["lag_name"], r["lag_member_port_name"]) for r in rows] == [
        ("lagA", "p1"),
        ("lagA", "p2"),
    ]
    assert rows[1]["lacp_packets_tx"] == 5
    assert rows[0]["lacp_packets_tx"] == 0


def test_lacp_results_skips_the_counter_view_when_not_asked():
    config, _ = _config()
    metrics = _metrics(config, {"LACP Drill Down": [_session()]})
    request = snappi.Api().metrics_request()
    request.lacp.column_names = ["collecting"]
    metrics.lacp_results(request.lacp)
    called = [c.args[0] for c in metrics._view_rows.call_args_list]
    assert called == ["LACP Drill Down"]


def test_lacp_results_empty_without_lacp_lags():
    config, _ = _config("static")
    metrics = _metrics(config, {})
    request = snappi.Api().metrics_request()
    assert metrics.lacp_results(request.lacp) == []
    metrics._view_rows.assert_not_called()


# ----------------------------------------------------------------------
# get_metrics dispatch
# ----------------------------------------------------------------------


@pytest.mark.parametrize("choice", ["lag", "lacp"])
def test_get_metrics_routes_to_lag_metrics_not_flow_results(choice):
    api = snappi_ixnetwork.Api(location="https://x:1", ext="ixnetwork")
    config, _ = _config()
    api._config = config
    request = api.metrics_request()
    getattr(request, choice)
    request.choice = choice
    api.lag_metrics = MagicMock()
    api.lag_metrics.results.return_value = [
        {"name": "lagA", "oper_status": "up", "member_ports_up": 1}
    ]
    api.lag_metrics.lacp_results.return_value = [
        {"lag_name": "lagA", "lag_member_port_name": "p1", "port_num": 1}
    ]
    api.traffic_item = MagicMock()
    with patch.object(api, "_connect"):
        response = api.get_metrics(request)
    api.traffic_item.results.assert_not_called()
    if choice == "lag":
        assert response.lag_metrics[0].name == "lagA"
    else:
        assert response.lacp_metrics[0].lag_member_port_name == "p1"


def test_port_stats_copies_assistant_rows_into_dicts():
    class Row(object):
        """Like the assistant's Row: indexing only, no .get"""

        def __init__(self, values):
            self._values = values

        def __getitem__(self, key):
            return self._values[key]

    config, _ = _config()
    api = MagicMock()
    api.snappi_config = config
    rows = [
        Row({"Port Name": "p1", "Frames Tx.": "5", "Valid Frames Rx.": "6"}),
    ]
    api.assistant.StatViewAssistant.return_value.Rows = rows
    stats = LagMetrics(api)._port_stats()
    assert stats["p1"]["Frames Tx."] == "5"
    # a column the view lacks becomes 0
    assert stats["p1"]["Bytes Tx."] == 0
    lag = config.lags[0]
    row = LagMetrics.lag_row(lag, [], stats, ["frames_tx", "bytes_tx"])
    assert (row["frames_tx"], row["bytes_tx"]) == (5, 0)


def test_port_stats_empty_when_the_view_is_unavailable():
    config, _ = _config()
    api = MagicMock()
    api.snappi_config = config
    api.assistant.StatViewAssistant.side_effect = Exception("no view")
    assert LagMetrics(api)._port_stats() == {}
