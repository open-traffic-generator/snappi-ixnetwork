"""LAG and LACP metrics (``get_metrics`` with ``lag`` and ``lacp``).

``lag``: one row per LAG, ``oper_status``, ``member_ports_up`` and the frame
and byte counters summed over the member ports.
``lacp``: one row per member port of a LAG that runs LACP.

Sources (IxNetwork statistics views):
- ``LACP Drill Down`` and ``Static LAG Drill Down``: one row per LAG session,
  that is per member port. ``Port`` is the LAG name, ``Device#`` the position
  of the session in the LAG (1 based, member port order, assumed),
  ``Link Aggregation Status`` is ``Aggregated`` for a member that is in the
  aggregate. The LACP view also has the actor and partner fields.
- ``LACP Per LAG Member Port``: LACPDU counters per member port.
- ``Port Statistics``: frame and byte counters of the member ports.

The column names were read from a chassis. The per-port views were empty on
that chassis, so the counters could not be seen with values, see
docs/LAG_METRICS.md.
"""

import time

# drill down view per LAG protocol
_DRILL_DOWN = {"lacp": "LACP Drill Down", "static": "Static LAG Drill Down"}
_LACP_PORT_VIEW = "LACP Per LAG Member Port"
_AGGREGATED = "aggregated"

# LagMetric counters: (field, Port Statistics column, type)
_PORT_COUNTERS = (
    ("frames_tx", "Frames Tx.", int),
    ("frames_rx", "Valid Frames Rx.", int),
    ("bytes_tx", "Bytes Tx.", int),
    ("bytes_rx", "Bytes Rx.", int),
    ("frames_tx_rate", "Frames Tx. Rate", float),
    ("frames_rx_rate", "Valid Frames Rx. Rate", float),
    ("bytes_tx_rate", "Bytes Tx. Rate", float),
    ("bytes_rx_rate", "Bytes Rx. Rate", float),
)


def _number(value, kind=int):
    try:
        return kind(float(str(value).replace(",", "")))
    except (TypeError, ValueError):
        return kind(0)


def _enabled(value):
    return str(value).strip().lower() in ("enabled", "true", "1", "yes")


class LagMetrics(object):
    def __init__(self, ixnetworkapi):
        self._api = ixnetworkapi

    # ------------------------------------------------------------------
    # parsing, no IxNetwork needed
    # ------------------------------------------------------------------
    @staticmethod
    def _wanted(columns, field):
        return len(columns) == 0 or field in columns

    @staticmethod
    def _members_of(lag):
        return [p.get("port_name") for p in lag.get("ports") or []]

    @staticmethod
    def member_for_session(lag, device_number):
        """Member port name of a session, by its 1 based position."""
        members = LagMetrics._members_of(lag)
        try:
            index = int(device_number)
        except (TypeError, ValueError):
            return None
        return members[index - 1] if 1 <= index <= len(members) else None

    @staticmethod
    def lag_row(lag, sessions, port_stats, columns, link_up=None):
        """The LagMetric dict of one LAG.

        sessions    rows of the drill down view for this LAG
        port_stats  {port name: Port Statistics row} (may be empty)
        link_up     member ports with a link, used when the LAG runs no
                    protocol and so has no sessions
        """
        row = {"name": lag.get("name")}
        if sessions is None:
            up = link_up if link_up is not None else 0
        else:
            up = len(
                [
                    s
                    for s in sessions
                    if str(s.get("Link Aggregation Status", "")).lower()
                    == _AGGREGATED
                ]
            )
        if LagMetrics._wanted(columns, "member_ports_up"):
            row["member_ports_up"] = up
        if LagMetrics._wanted(columns, "oper_status"):
            row["oper_status"] = "up" if up > 0 else "down"
        members = LagMetrics._members_of(lag)
        for field, column, kind in _PORT_COUNTERS:
            if not LagMetrics._wanted(columns, field):
                continue
            row[field] = sum(
                _number(port_stats.get(m, {}).get(column), kind)
                for m in members
            )
        return row

    @staticmethod
    def lacp_rows(lag, sessions, member_counters, columns, member_names):
        """The LacpMetric dicts of one LAG, one per session.

        member_counters  {physical port name: LACP Per LAG Member Port row}
        member_names     requested member port names, [] for all
        """
        rows = []
        for session in sessions:
            member = LagMetrics.member_for_session(lag, session.get("Device#"))
            if member is None:
                continue
            if len(member_names) > 0 and member not in member_names:
                continue
            counters = member_counters.get(member, {})
            values = {
                "lag_name": lag.get("name"),
                "lag_member_port_name": member,
            }
            fields = (
                ("system_id", session.get("Actor System Id")),
                ("port_num", _number(session.get("Actor Port Number"))),
                ("oper_key", _number(session.get("Actor Operational Key"))),
                (
                    "activity",
                    str(session.get("Actor Lacp Activity", "")).lower(),
                ),
                (
                    "timeout",
                    str(session.get("Actor LACPDU Timeout", "")).lower(),
                ),
                (
                    "aggregatable",
                    str(session.get("Actor Aggregation Enabled", ""))
                    .lower()
                    .startswith("aggregatable"),
                ),
                (
                    "synchronization",
                    (
                        "in_sync"
                        if str(session.get("Actor Synchronized Flag", ""))
                        .lower()
                        .replace(" ", "")
                        == "insync"
                        else "out_sync"
                    ),
                ),
                ("collecting", _enabled(session.get("Actor Collecting Flag"))),
                (
                    "distributing",
                    _enabled(session.get("Actor Distributing Flag")),
                ),
                ("partner_id", session.get("Partner System Id")),
                (
                    "partner_key",
                    _number(session.get("Partner Operational Key")),
                ),
                (
                    "partner_port_num",
                    _number(session.get("Partner Port Number")),
                ),
                ("lacp_packets_tx", _number(counters.get("LACPDU Tx"))),
                ("lacp_packets_rx", _number(counters.get("LACPDU Rx"))),
                (
                    "lacp_rx_errors",
                    _number(counters.get("LACPDU Malformed Rx")),
                ),
            )
            for field, value in fields:
                if LagMetrics._wanted(columns, field):
                    values[field] = value
            rows.append(values)
        return rows

    # ------------------------------------------------------------------
    # IxNetwork reads
    # ------------------------------------------------------------------
    def _ixnetwork(self):
        return self._api.assistant._ixnetwork

    def _view_rows(self, caption, timeout=30):
        """All rows of a statistics view as {column caption: value}. An
        absent view (protocol not started, nothing configured) gives []."""
        views = self._ixnetwork().Statistics.View.find(
            Caption="^%s$" % caption
        )
        if len(views) == 0:
            return []
        view = views[0]
        end = time.time() + timeout
        while True:
            view.Refresh()
            if view.Data.IsReady:
                break
            if time.time() > end:
                raise Exception("View %s is not ready" % caption)
            time.sleep(0.5)
        total = view.Data.TotalRows
        if not total:
            return []
        view.Data.PageSize = total
        columns = list(view.Data.ColumnCaptions)
        return [dict(zip(columns, value[0])) for value in view.Data.PageValues]

    def _port_stats(self):
        """{port name: {column: value}} of the Port Statistics view, {} when
        the view has no rows. The assistant's Row objects only support
        indexing, so the counters are copied into plain dicts."""
        try:
            table = self._api.assistant.StatViewAssistant("Port Statistics")
            stats = {}
            for row in table.Rows:
                values = {}
                for _, column, _ in _PORT_COUNTERS:
                    try:
                        values[column] = row[column]
                    except Exception:
                        values[column] = 0
                stats[row["Port Name"]] = values
            return stats
        except Exception:
            return {}

    def _link_up_ports(self, lag):
        try:
            vports = self._api.select_vports()
        except Exception:
            return 0
        return len(
            [
                m
                for m in self._members_of(lag)
                if vports.get(m, {}).get("connectionState")
                == "connectedLinkUp"
            ]
        )

    def _requested_lags(self, request):
        names = request.get("lag_names")
        lags = list(self._api.snappi_config.lags)
        if names is None or len(names) == 0:
            return lags
        return [lag for lag in lags if lag.get("name") in names]

    @staticmethod
    def _columns(request):
        columns = request.get("column_names")
        return list(columns) if columns else []

    @staticmethod
    def _protocol(lag):
        protocol = lag.get("protocol")
        return protocol.choice if protocol is not None else None

    @staticmethod
    def _sessions_of(lag, rows):
        return [r for r in rows if r.get("Port") == lag.get("name")]

    def results(self, request):
        """Rows for a LagMetricsRequest."""
        columns = self._columns(request)
        lags = self._requested_lags(request)
        if len(lags) == 0:
            return []
        needs_stats = any(
            self._wanted(columns, field) for field, _, _ in _PORT_COUNTERS
        )
        port_stats = self._port_stats() if needs_stats else {}
        drill_rows = {}
        result = []
        for lag in lags:
            choice = self._protocol(lag)
            sessions = None
            link_up = None
            if choice in _DRILL_DOWN:
                if choice not in drill_rows:
                    drill_rows[choice] = self._view_rows(_DRILL_DOWN[choice])
                sessions = self._sessions_of(lag, drill_rows[choice])
            else:
                link_up = self._link_up_ports(lag)
            result.append(
                self.lag_row(lag, sessions, port_stats, columns, link_up)
            )
        return result

    def lacp_results(self, request):
        """Rows for a LacpMetricsRequest."""
        columns = self._columns(request)
        member_names = request.get("lag_member_port_names") or []
        lags = [
            lag
            for lag in self._requested_lags(request)
            if self._protocol(lag) == "lacp"
        ]
        if len(lags) == 0:
            return []
        sessions = self._view_rows(_DRILL_DOWN["lacp"])
        counters = {}
        if any(
            self._wanted(columns, f)
            for f in ("lacp_packets_tx", "lacp_packets_rx", "lacp_rx_errors")
        ):
            counters = {
                r.get("Physical Port"): r
                for r in self._view_rows(_LACP_PORT_VIEW)
            }
        result = []
        for lag in lags:
            result.extend(
                self.lacp_rows(
                    lag,
                    self._sessions_of(lag, sessions),
                    counters,
                    columns,
                    member_names,
                )
            )
        return result
