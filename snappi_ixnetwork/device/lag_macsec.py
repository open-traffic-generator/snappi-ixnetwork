"""Hardware (inline crypto) MACsec on LAG member ports,
``lags[].ports[].macsec``.

Design: docs/HW_MACSEC_LAG_PLAN.md. IxNetwork keeps one ``macsec`` node per
LAG Ethernet (multiplier 1) next to ``lagportlacp``. Per member port values
are list valued multivalues in member port order. The node only exists after
``Lag.LagMode.LagL23Protocol`` names the protocol.

This module has two halves:
- ``validate`` needs no IxNetwork connection and runs before any REST call.
- ``l23_protocol_imports`` / ``node_imports`` build the ImportConfig payload
  entries that ``Lag`` pushes.

Key generation: ``static_key`` (SAK pools on the macsec node) or ``mka``
(one ``mka`` node per LAG next to the macsec node, PSK only). All member
ports of a LAG use the same one.
"""

import re

from snappi_ixnetwork.device.macsec import Macsec
from snappi_ixnetwork.device.macsec_hw import MacsecHw
from snappi_ixnetwork.device.base import MultiValue
from snappi_ixnetwork.device.mka import Mka
from snappi_ixnetwork.exceptions import SnappiIxnException

# IxNetwork `LagL23Protocol` names (space separated in the multivalue)
L23_MACSEC = "macsec"
L23_MACSEC_MKA = "macsec mka"

# the OTG hardware implementation limits a LAG to this many PSKs
MAX_PSKS = 10

# Bytes MACsec adds to every frame: SecTAG with the SCI (16) plus the ICV
# (16). It is the worst case, so the device MTU never lets a frame outgrow
# the member port MTU.
MACSEC_OVERHEAD = 32

# member speeds accepted for hardware MACsec in a LAG. The reference OTG
# implementation only allows 100G, the others are not yet verified on a
# chassis (docs/HW_MACSEC_LAG_PLAN.md, L12).
SUPPORTED_SPEEDS = (
    "speed_50_gbps",
    "speed_100_gbps",
    "speed_200_gbps",
    "speed_400_gbps",
)

_CIPHER_ENUM = Macsec._CIPHER["cipher_suite"]["enum_map"]
_OFFSET_ENUM = Macsec._CIPHER["confidentiality_offset"]["enum_map"]


def _bad(message, *args):
    raise SnappiIxnException(400, message % args if args else message)


def _where(lag, port):
    return "lag %s, port %s" % (lag.get("name"), port.get("port_name"))


class LagMacsec(object):
    # ------------------------------------------------------------------
    # validation
    # ------------------------------------------------------------------
    @staticmethod
    def macsec_ports(lag):
        """Member ports of a LAG that carry macsec."""
        return [p for p in (lag.get("ports") or []) if p.get("macsec")]

    @staticmethod
    def has_macsec(lag):
        return len(LagMacsec.macsec_ports(lag)) > 0

    @staticmethod
    def validate(config):
        """400 for every LAG MACsec configuration that cannot be realised.
        Needs no IxNetwork connection."""
        lag_names = set()
        speeds = LagMacsec._port_speeds(config)
        for lag in config.lags:
            ports = lag.get("ports") or []
            with_macsec = LagMacsec.macsec_ports(lag)
            if len(with_macsec) == 0:
                continue
            lag_names.add(lag.get("name"))
            if len(with_macsec) != len(ports):
                missing = [
                    p.get("port_name") for p in ports if not p.get("macsec")
                ]
                _bad(
                    "Lag %s: macsec is configured in some ports but not in "
                    "port %s. Configure it on all ports of a LAG or on none",
                    lag.get("name"),
                    ", ".join(missing),
                )
            for port in ports:
                LagMacsec._validate_port(lag, port, speeds)
            LagMacsec._validate_uniform(lag, ports)
            LagMacsec._validate_unique_ethernets(lag, ports)
        LagMacsec._validate_device_conflicts(config, lag_names)
        LagMacsec._validate_per_port_options(config)

    @staticmethod
    def _port_speeds(config):
        speeds = {}
        for layer1 in config.layer1:
            for port_name in layer1.get("port_names") or []:
                speeds[port_name] = layer1.get("speed")
        return speeds

    @staticmethod
    def _validate_port(lag, port, speeds):
        where = _where(lag, port)
        speed = speeds.get(port.get("port_name"))
        if speed is not None and speed not in SUPPORTED_SPEEDS:
            _bad(
                "Hardware macsec in LAG (%s) is supported only with %s, "
                "the port speed is %s"
                % (where, ", ".join(SUPPORTED_SPEEDS), speed)
            )
        macsec = port.get("macsec")
        secy = macsec.get("secure_entity")
        if secy is None or secy.get("name") is None:
            _bad("MACsec (%s): secure_entity is missing" % where)
        protocol = secy.get("key_generation_protocol")
        if protocol is None or protocol.choice is None:
            _bad("MACsec (%s): key_generation_protocol is missing" % where)
        if protocol.choice == "mka":
            LagMacsec._validate_mka(where, protocol.get("mka"))
            static_key = None
        else:
            static_key = protocol.get("static_key")
            if static_key is None:
                _bad("MACsec (%s): static_key is missing" % where)
        data_plane = secy.get("data_plane")
        if data_plane is None or data_plane.choice != "encapsulation":
            _bad(
                "MACsec (%s): data_plane no_encapsulation is not supported "
                "on LAG ports, use encapsulation" % where
            )
        encapsulation = data_plane.get("encapsulation")
        engine = encapsulation.get("crypto_engine")
        if engine is None or engine.choice != "encrypt_decrypt":
            _bad(
                "MACsec (%s): crypto_engine encrypt_decrypt is required"
                % where
            )
        acceleration = engine.encrypt_decrypt.get("hardware_acceleration")
        if acceleration is None or acceleration.choice != "inline_crypto":
            _bad(
                "MACsec (%s): software MACsec is not available on LAG "
                "ports, use hardware_acceleration inline_crypto" % where
            )
        rx = encapsulation.get("rx")
        if rx is not None:
            if rx.get("replay_protection"):
                _bad(
                    "MACsec (%s): replay_protection is not supported by "
                    "inline crypto" % where
                )
            validate_frames = rx.get("validate_frames")
            if (
                validate_frames is not None
                and validate_frames.choice == "strict"
            ):
                _bad(
                    "MACsec (%s): validate_frames strict is not supported by "
                    "inline crypto, only check" % where
                )
        if static_key is None:
            return
        Macsec._validate_static_key(secy.get("name"), static_key)
        for direction in ("tx", "rx"):
            side = static_key.get(direction)
            channels = (
                side.get("secure_channels") if side is not None else None
            )
            if channels is None or len(channels) == 0:
                _bad(
                    "MACsec (%s): static_key.%s needs one secure channel"
                    % (where, direction)
                )

    @staticmethod
    def _validate_mka(where, kay):
        if kay is None:
            _bad("MACsec (%s): mka is missing" % where)
        basic = kay.get("basic")
        key_source = basic.key_source
        if key_source.choice != "psk":
            _bad(
                "MACsec (%s): MKA key_source %s is not supported, only psk "
                "is" % (where, key_source.choice)
            )
        psks = len(key_source.psks)
        if psks == 0:
            _bad("MACsec (%s): MKA has no PSK" % where)
        if psks > MAX_PSKS:
            _bad(
                "MACsec (%s): MKA has %d PSKs, greater than supported value "
                "%d" % (where, psks, MAX_PSKS)
            )
        channels = len(kay.tx.secure_channels)
        if channels != 1:
            _bad(
                "MACsec (%s): MKA needs exactly one Tx secure channel, "
                "found %d" % (where, channels)
            )

    @staticmethod
    def key_protocol(port):
        """ "static_key" or "mka" of a member port."""
        return port.macsec.secure_entity.key_generation_protocol.choice

    @staticmethod
    def _rekey_signature(rekey):
        if rekey is None or rekey.choice is None:
            return (None, None, None, None)
        timer = (
            rekey.get("timer_based") if rekey.choice == "timer_based" else None
        )
        return (
            rekey.choice,
            timer.choice if timer is not None else None,
            timer.get("interval") if timer is not None else None,
            timer.get("fixed_count") if timer is not None else None,
        )

    @staticmethod
    def _mka_signature(port):
        kay = port.macsec.secure_entity.key_generation_protocol.mka
        basic = kay.basic
        key_server = kay.get("key_server")
        return (
            ("MKA key_source", basic.key_source.choice),
            ("MKA mka_life_time", basic.mka_life_time),
            ("MKA key_derivation_function", basic.key_derivation_function),
            ("MKA rekey_mode", LagMacsec._rekey_signature(basic.rekey_mode)),
            (
                "MKA key_server rekey thresholds",
                (
                    (
                        key_server.get("rekey_threshold_pn"),
                        key_server.get("rekey_threshold_xpn"),
                    )
                    if key_server is not None
                    else None
                ),
            ),
            ("MKA PSK count", len(basic.key_source.psks)),
            ("MKA Tx secure channel count", len(kay.tx.secure_channels)),
            ("exclude_protocols lacp", LagMacsec._lacp_excluded(port)),
        )

    @staticmethod
    def _signature(port):
        """Values that are node level in IxNetwork, so every member port of
        the LAG must agree on them."""
        if LagMacsec.key_protocol(port) == "mka":
            return LagMacsec._mka_signature(port)
        secy = port.macsec.secure_entity
        static_key = secy.key_generation_protocol.static_key
        rekey = static_key.tx.get("rekey_mode")
        rekey_choice = rekey.choice if rekey is not None else None
        timer = None
        if rekey_choice == "timer_based":
            timer = rekey.timer_based.choice
        tx_saks = len(static_key.tx.secure_channels[0].saks)
        rx_saks = len(static_key.rx.secure_channels[0].saks)
        excluded = LagMacsec._lacp_excluded(port)
        return (
            ("static_key tx rekey mode", (rekey_choice, timer)),
            ("static_key tx SAK count", tx_saks),
            ("static_key rx SAK count", rx_saks),
            ("exclude_protocols lacp", excluded),
        )

    @staticmethod
    def member_mtu(lag):
        """MTU the MACsec member ports of a LAG leave for the device
        Ethernet above them: the smallest member Ethernet MTU minus the
        MACsec overhead, or None when the LAG has no macsec member."""
        mtus = [
            port.get("ethernet").get("mtu")
            for port in LagMacsec.macsec_ports(lag)
            if port.get("ethernet") is not None
            and port.get("ethernet").get("mtu") is not None
        ]
        if len(mtus) == 0:
            return None
        return min(mtus) - MACSEC_OVERHEAD

    @staticmethod
    def device_mtu(config, ethernet):
        """MTU for a device Ethernet connected to a LAG with macsec members:
        max(device Ethernet MTU, member Ethernet MTU - MACsec overhead).
        Returns the device's own MTU when the Ethernet is not on such a LAG,
        so a larger than default MTU (e.g. BGP with a big route range)
        fits through the MACsec members."""
        own = ethernet.get("mtu")
        lag_names = {lag.get("name") for lag in config.lags}
        lag_name = LagMacsec._connected_lag(
            ethernet.get("connection"), lag_names
        )
        if lag_name is None:
            return own
        for lag in config.lags:
            if lag.get("name") != lag_name:
                continue
            member = LagMacsec.member_mtu(lag)
            if member is None:
                return own
            return member if own is None else max(own, member)
        return own

    @staticmethod
    def _validate_uniform(lag, ports):
        first_protocol = LagMacsec.key_protocol(ports[0])
        for port in ports[1:]:
            if LagMacsec.key_protocol(port) != first_protocol:
                _bad(
                    "Lag %s: ports %s (%s) and %s (%s) use different "
                    "key_generation_protocol. A LAG has one MKA node, use "
                    "the same protocol on all ports",
                    lag.get("name"),
                    ports[0].get("port_name"),
                    first_protocol,
                    port.get("port_name"),
                    LagMacsec.key_protocol(port),
                )
        first = LagMacsec._signature(ports[0])
        for port in ports[1:]:
            current = LagMacsec._signature(port)
            for (label, expected), (_, value) in zip(first, current):
                if value != expected:
                    _bad(
                        "Lag %s: %s differs between ports %s (%s) and %s "
                        "(%s). It is a LAG level setting, all ports must "
                        "use the same value",
                        lag.get("name"),
                        label,
                        ports[0].get("port_name"),
                        expected,
                        port.get("port_name"),
                        value,
                    )

    @staticmethod
    def _validate_unique_ethernets(lag, ports):
        seen = {}
        for port in ports:
            name = port.ethernet.get("name")
            if name in seen:
                _bad(
                    "Lag %s: ports %s and %s share ethernet name %s, macsec "
                    "entry already exists",
                    lag.get("name"),
                    seen[name],
                    port.get("port_name"),
                    name,
                )
            seen[name] = port.get("port_name")

    @staticmethod
    def _validate_device_conflicts(config, lag_names):
        if len(lag_names) == 0:
            return
        for device in config.devices:
            if device.get("macsec") is None:
                continue
            for ethernet in device.get("ethernets") or []:
                lag_name = LagMacsec._connected_lag(
                    ethernet.get("connection"), lag_names
                )
                if lag_name in lag_names:
                    _bad(
                        "Device %s has macsec on ethernet %s connected to lag "
                        "%s. LAG macsec is already configured in the same "
                        "port",
                        device.get("name"),
                        ethernet.get("name"),
                        lag_name,
                    )

    @staticmethod
    def _validate_per_port_options(config):
        lag_ports = set()
        for lag in config.lags:
            if LagMacsec.has_macsec(lag):
                for port in lag.get("ports") or []:
                    lag_ports.add(port.get("port_name"))
        options = config.get("options")
        if options is None or len(lag_ports) == 0:
            return
        for per_port in options.get("per_port_options") or []:
            if per_port.get("port_name") not in lag_ports:
                continue
            for protocol in per_port.get("protocols") or []:
                if protocol.choice == "macsec":
                    _bad(
                        "Port %s is a LAG member with macsec. "
                        "per_port_options macsec does not apply to LAG ports",
                        per_port.get("port_name"),
                    )

    @staticmethod
    def flow_lag(config, flow):
        """The LAG with macsec that a macsec flow transmits over, or None.
        Flows between devices name their endpoints, and a device on a LAG
        Ethernet maps to that LAG. Only one transmitting LAG is supported,
        as in the OTG hardware implementation."""
        tx_rx = flow.get("tx_rx")
        if tx_rx is None or tx_rx.choice != "device":
            return None
        if "macsec" not in [h.parent.choice for h in flow.get("packet") or []]:
            return None
        endpoint_lags = LagMacsec._endpoint_lags(config)
        lag_names = []
        for name in tx_rx.device.get("tx_names") or []:
            lag_name = endpoint_lags.get(name)
            if lag_name is not None and lag_name not in lag_names:
                lag_names.append(lag_name)
        lags = [
            lag
            for lag in config.lags
            if lag.get("name") in lag_names and LagMacsec.has_macsec(lag)
        ]
        if len(lags) > 1:
            _bad(
                "Flow %s transmits from more than one LAG with macsec (%s), "
                "only one is supported",
                flow.get("name"),
                ", ".join(lag.get("name") for lag in lags),
            )
        return lags[0] if len(lags) == 1 else None

    # The member's id and SC index in the MacsecHw header metadata are its
    # position in the LAG, counted from this base. The customer config
    # (IxNetwork generated, one member) has 0 for its only member. The OTG
    # hardware implementation uses the position of the port in the session
    # plus 1 for the id, and one SC index for all members. Unconfirmed, see
    # docs/HW_MACSEC_LAG_PLAN.md 8.1.
    MEMBER_ID_BASE = 0

    @staticmethod
    def member_flow_metadata(lag):
        """The MacsecHw header metadata of each member port of a LAG, in
        member order: {lagMemberPortId, scIndex, confEnabled, sysid, portid}.
        TCI bits are left at the IxNetwork defaults."""
        result = []
        for position, port in enumerate(LagMacsec.macsec_ports(lag)):
            protocol = port.macsec.secure_entity.key_generation_protocol
            if protocol.choice == "mka":
                kay = protocol.mka
                key_server = kay.get("key_server")
                offset = (
                    key_server.get("confidentialty_offset")
                    if key_server is not None
                    else None
                )
                confidential = offset != "no_confidentiality"
                txsc = kay.tx.secure_channels[0]
            else:
                static_key = protocol.static_key
                confidential = bool(static_key.confidentiality)
                txsc = static_key.tx.secure_channels[0]
            result.append(
                {
                    "lagMemberPortId": LagMacsec.MEMBER_ID_BASE + position,
                    "scIndex": LagMacsec.MEMBER_ID_BASE + position,
                    "confEnabled": 1 if confidential else 0,
                    "sci.sysid": txsc.system_id,
                    "sci.portid": txsc.port_id,
                }
            )
        return result

    # ------------------------------------------------------------------
    # metrics
    # ------------------------------------------------------------------
    @staticmethod
    def member_names(config, kind="secy"):
        """{lag name: [(member port name, name)]} for LAGs with macsec, in
        member port order. kind "secy" gives the secure entity names (macsec
        metrics), "kay" the MKA names (mka metrics, MKA ports only)."""
        result = {}
        for lag in config.lags:
            members = []
            for port in LagMacsec.macsec_ports(lag):
                secy = port.macsec.get("secure_entity")
                if secy is None:
                    continue
                if kind == "kay":
                    protocol = secy.get("key_generation_protocol")
                    kay = (
                        protocol.get("mka")
                        if protocol is not None and protocol.choice == "mka"
                        else None
                    )
                    name = kay.get("name") if kay is not None else None
                else:
                    name = secy.get("name")
                if name is not None:
                    members.append((port.get("port_name"), name))
            if len(members) > 0:
                result[lag.get("name")] = members
        return result

    @staticmethod
    def resolve_metric_row(data, members_by_lag):
        """Name a statistics row of a LAG macsec or mka node.

        IxNetwork has one node per LAG, with one session per member port.
        The row says which member it is by a "Port" column when the view has
        one, otherwise by "Device#" (1 based, member port order) under the
        LAG's name. Returns the member's name, or None when the row does not
        belong to a LAG or cannot be told apart."""
        port = data.get("Port")
        group = data.get("Device Group")
        for lag_name, members in members_by_lag.items():
            if port is not None:
                for member_port, name in members:
                    if port == member_port:
                        return name
            if group != lag_name:
                continue
            if len(members) == 1:
                return members[0][1]
            try:
                index = int(data.get("Device#"))
            except (TypeError, ValueError):
                return None
            if 1 <= index <= len(members):
                return members[index - 1][1]
        return None

    # ------------------------------------------------------------------
    # flows
    # ------------------------------------------------------------------
    @staticmethod
    def _macsec_member_ports(config):
        """{port name: lag name} of LAG member ports that carry macsec"""
        result = {}
        for lag in config.lags:
            for port in LagMacsec.macsec_ports(lag):
                result[port.get("port_name")] = lag.get("name")
        return result

    @staticmethod
    def _connected_lag(connection, lag_names):
        """The LAG an Ethernet connection points to, or None. A device is
        connected to a LAG by connection.lag_name, or (as in the older
        configs) by naming the LAG in connection.port_name."""
        if connection is None:
            return None
        if connection.choice == "lag_name":
            return connection.get("lag_name")
        port_name = connection.get("port_name")
        return port_name if port_name in lag_names else None

    @staticmethod
    def _endpoint_lags(config):
        """{device, ethernet, ipv4 or ipv6 name: lag name} for devices whose
        Ethernet is connected to a LAG."""
        result = {}
        lag_names = {lag.get("name") for lag in config.lags}
        for device in config.devices:
            for ethernet in device.get("ethernets") or []:
                lag_name = LagMacsec._connected_lag(
                    ethernet.get("connection"), lag_names
                )
                if lag_name is None:
                    continue
                names = [device.get("name"), ethernet.get("name")]
                for key in ("ipv4_addresses", "ipv6_addresses"):
                    names.extend(
                        a.get("name") for a in ethernet.get(key) or []
                    )
                for name in names:
                    result[name] = lag_name
        return result

    @staticmethod
    def validate_flows(config):
        """Flows over LAG MACsec. IxNetwork builds the MacsecHw stack of a
        flow between devices by itself, so device flows need nothing here.
        A raw port flow cannot carry the stack, say so instead of failing
        later with a generic error. Returns the names of LAGs with more than
        one macsec member that a macsec flow runs over (see
        docs/HW_MACSEC_LAG_PLAN.md, L7)."""
        member_ports = LagMacsec._macsec_member_ports(config)
        if len(member_ports) == 0:
            return []
        endpoint_lags = LagMacsec._endpoint_lags(config)
        multi_member = []
        for flow in config.flows:
            headers = [h.parent.choice for h in flow.get("packet") or []]
            if "macsec" not in headers:
                continue
            if headers.count("macsec") > 1:
                _bad(
                    "Flow %s has more than one macsec header, only one is "
                    "allowed",
                    flow.get("name"),
                )
            tx_rx = flow.get("tx_rx")
            if tx_rx is None:
                continue
            if tx_rx.choice == "port":
                port = tx_rx.port
                names = [port.get("tx_name")] + list(
                    port.get("rx_names") or []
                )
                if port.get("rx_name") is not None:
                    names.append(port.get("rx_name"))
                for name in names:
                    if name in member_ports:
                        _bad(
                            "Flow %s has a macsec header on port %s, a "
                            "member of lag %s with macsec. A macsec header "
                            "is not supported in port flows. Use device "
                            "endpoints connected to the lag",
                            flow.get("name"),
                            name,
                            member_ports[name],
                        )
            elif tx_rx.choice == "device":
                device = tx_rx.device
                names = list(device.get("tx_names") or []) + list(
                    device.get("rx_names") or []
                )
                LagMacsec.flow_lag(config, flow)
                for name in names:
                    lag_name = endpoint_lags.get(name)
                    if lag_name is None or lag_name in multi_member:
                        continue
                    lag = [x for x in config.lags if x.get("name") == lag_name]
                    if (
                        len(lag) == 1
                        and len(LagMacsec.macsec_ports(lag[0])) > 1
                    ):
                        multi_member.append(lag_name)
        return multi_member

    # ------------------------------------------------------------------
    # value mapping
    # ------------------------------------------------------------------
    @staticmethod
    def _lacp_excluded(port):
        exclude = port.macsec.get("exclude_protocols")
        if exclude is None or exclude.choice != "per_protocol":
            return False
        return bool(exclude.per_protocol.get("lacp"))

    @staticmethod
    def secy_values(port):
        """{IxNetwork macsec attribute: value} for one member port. Scalar
        mapping only, so it can be combined into per member lists."""
        secy = port.macsec.secure_entity
        protocol = secy.key_generation_protocol
        encapsulation = secy.data_plane.encapsulation
        engine = encapsulation.crypto_engine.encrypt_decrypt
        values = {
            "endStation": encapsulation.tx.end_station,
            # the LAG model has no include_sci. Same as the OTG hardware
            # implementation, always include it.
            "includeSci": True,
            "replayWindowSize": encapsulation.rx.replay_window,
            "excludedProtocols": (
                "lacp" if LagMacsec._lacp_excluded(port) else ""
            ),
        }
        tx_pn = engine.get("tx_pn")
        if tx_pn is not None:
            values["startingPn"] = tx_pn.starting_pn
            values["startingXpn"] = tx_pn.starting_xpn
        if protocol.choice == "mka":
            # cipher, SCI and keys come from the mka node
            return values
        static_key = protocol.static_key
        values["cipherSuite"] = _CIPHER_ENUM[static_key.cipher_suite]
        values["enableConfidentiality"] = static_key.confidentiality
        values["confidentialityOffset"] = _OFFSET_ENUM[
            static_key.confidentiality_offset
        ]
        txsc = static_key.tx.secure_channels[0]
        rxsc = static_key.rx.secure_channels[0]
        values["systemId"] = txsc.system_id
        values["portId"] = txsc.port_id
        values["dutSciMac"] = rxsc.dut_sci_system_id
        values["dutSciPortId"] = rxsc.dut_sci_port_id
        values["dutMsbOfXpn"] = rxsc.dut_msb_xpn
        return values

    @staticmethod
    def node_values(ports):
        """Attribute values of the LAG macsec node. Per member values are
        lists in member port order, LAG level values are scalars."""
        per_port = [LagMacsec.secy_values(p) for p in ports]
        values = {}
        for key in per_port[0]:
            member_values = [v[key] for v in per_port if key in v]
            # Writing endStation and includeSci as lists (even identical
            # ones) makes IxNetwork drop the SCI and fail traffic apply, so
            # a value that is the same on all members stays a single value.
            values[key] = (
                member_values[0]
                if len({str(x) for x in member_values}) == 1
                else member_values
            )
        first = ports[0].macsec.secure_entity.key_generation_protocol
        if first.choice == "mka":
            return values
        static_key = first.static_key
        rekey = {}
        rekey_mode = static_key.tx.get("rekey_mode")
        if rekey_mode is not None and rekey_mode.choice is not None:
            MacsecHw().config_rekey_mode(rekey_mode, rekey)
        values.update(rekey)
        values["txSakPoolSize"] = len(static_key.tx.secure_channels[0].saks)
        values["rxSakPoolSize"] = len(static_key.rx.secure_channels[0].saks)
        return values

    @staticmethod
    def sak_pool_values(ports, direction):
        """{IxNetwork SAK pool attribute: values}. One entry per member port
        and SAK, member port major (all SAKs of port 1, then port 2, ...)."""
        out = {}
        for port in ports:
            secy = port.macsec.secure_entity
            static_key = secy.key_generation_protocol.static_key
            side = getattr(static_key, direction)
            saks = side.secure_channels[0].saks
            cipher = static_key.cipher_suite
            key_attr = "%sSak%s" % (
                direction,
                (
                    "128"
                    if cipher in ("gcm_aes_128", "gcm_aes_xpn_128")
                    else "256"
                ),
            )
            out.setdefault(key_attr, []).extend(s.sak for s in saks)
            if cipher in ("gcm_aes_xpn_128", "gcm_aes_xpn_256"):
                out.setdefault("%sSsci" % direction, []).extend(
                    s.ssci for s in saks
                )
                out.setdefault("%sSalt" % direction, []).extend(
                    s.salt for s in saks
                )
        return out

    # ------------------------------------------------------------------
    # ImportConfig payload
    # ------------------------------------------------------------------
    @staticmethod
    def multivalue(source, attribute, value):
        xpath = "/multivalue[@source = '{0} {1}']".format(source, attribute)
        if isinstance(value, list):
            return {"xpath": "{0}/valueList".format(xpath), "values": value}
        return {"xpath": "{0}/singleValue".format(xpath), "value": value}

    _MV_SOURCE = re.compile(r"^/multivalue\[@source = '(.*) (\w+)'\]/")

    @staticmethod
    def requested_values(imports, node_xpath):
        """{attribute: value or list} written as multivalues on node_xpath
        by these ImportConfig entries."""
        requested = {}
        for entry in imports:
            found = LagMacsec._MV_SOURCE.match(entry["xpath"])
            if found is None or found.group(1) != node_xpath:
                continue
            requested[found.group(2)] = (
                entry["values"] if "values" in entry else entry["value"]
            )
        return requested

    @staticmethod
    def unapplied(requested, read):
        """Messages for attributes whose read back values differ from the
        requested ones. read is {attribute: [value per member]}; attributes
        missing from read are skipped. A single requested value applies to
        every member. Case is ignored (IxNetwork normalises enums)."""
        messages = []
        for attribute, value in requested.items():
            if attribute not in read:
                continue
            actual = [str(v).lower() for v in read[attribute]]
            if isinstance(value, list):
                wanted = [str(v).lower() for v in value]
                if len(wanted) != len(actual):
                    continue
            else:
                wanted = [str(value).lower()] * len(actual)
            if wanted != actual:
                messages.append(
                    "%s: requested %s, IxNetwork has %s"
                    % (attribute, value, list(read[attribute]))
                )
        return messages

    @staticmethod
    def l23_protocol_imports(lag_xpath, mka=False):
        """Name the protocols the LAG carries. Must be pushed before the
        macsec and mka nodes are addressed."""
        return [
            LagMacsec.multivalue(
                lag_xpath + "/lagMode",
                "lagL23Protocol",
                L23_MACSEC_MKA if mka else L23_MACSEC,
            )
        ]

    # ------------------------------------------------------------------
    # MKA
    # ------------------------------------------------------------------
    # node level attributes that are children of the mka node
    _MKA_CHILDREN = ("cakCache", "txChannels")

    # Attributes IxNetwork holds as plain (non multivalue) properties.
    # ImportConfig silently ignores a plain value for any other attribute,
    # so everything not listed here is written as a multivalue.
    _MKA_PLAIN = (
        "mkaLifeTime",
        "keyType",
        "cakCount",
        "rekeyMode",
        "rekeyBehaviour",
        "periodicRekeyInterval",
    )
    _MKA_CHILD_PLAIN = {"cakCache": ("overlappingKeys",), "txChannels": ()}

    @staticmethod
    def _mka_port_values(port):
        """The attributes of one member port's MKA, built with the device
        MKA mapping (Mka) so both stay in step. Returns (attributes,
        {child node name: attributes})."""
        kay = port.macsec.secure_entity.key_generation_protocol.mka
        mka = Mka(None)
        tree = {}
        basic = kay.basic
        mka.configure_multivalues(basic, tree, Mka._BASIC)
        tree["mkaLifeTime"] = basic.mka_life_time
        tree["keyType"] = basic.key_source.choice
        mka._config_key_source(basic, tree)
        mka._config_rekey_mode(basic, tree)
        mka._config_supported_cipher_suites(basic, tree)
        mka._config_txsc(kay, tree)
        mka._config_keyserver(kay, tree)
        children = {}
        for name in LagMacsec._MKA_CHILDREN:
            node = tree.pop(name)[0]
            children[name] = {
                k: LagMacsec._plain(v)
                for k, v in node.items()
                if k not in ("xpath", "name")
            }
        return (
            {k: LagMacsec._plain(v) for k, v in tree.items()},
            children,
        )

    @staticmethod
    def _plain(value):
        return value.value if isinstance(value, MultiValue) else value

    @staticmethod
    def mka_values(ports):
        """(node attributes, {child: attributes}) for the LAG mka node.
        Per member values become lists in member port order when they differ,
        a value that is the same on all members stays a single value. Child
        node lists are member port major (all PSKs of port 1, then port 2)."""
        per_port = [LagMacsec._mka_port_values(p) for p in ports]
        node = {}
        for key in per_port[0][0]:
            values = [attrs[key] for attrs, _ in per_port]
            node[key] = (
                values[0] if len({str(v) for v in values}) == 1 else values
            )
        children = {}
        for name in LagMacsec._MKA_CHILDREN:
            merged = {}
            for _, child in per_port:
                for key, value in child[name].items():
                    if isinstance(value, list):
                        merged.setdefault(key, []).extend(value)
                    else:
                        merged.setdefault(key, []).append(value)
            # overlappingKeys is one flag for the node
            if "overlappingKeys" in merged:
                merged["overlappingKeys"] = any(merged["overlappingKeys"])
            children[name] = merged
        return node, children

    @staticmethod
    def mka_imports(lag_xpath, ports):
        """Entries for the mka node, in push order: the node itself, then
        its CAK cache and Tx channels."""
        node_xpath = lag_xpath + "/protocolStack/ethernet[1]/mka[1]"
        node, children = LagMacsec.mka_values(ports)
        plain = {"xpath": node_xpath}
        imports = []
        for attribute, value in node.items():
            if attribute in LagMacsec._MKA_PLAIN:
                plain[attribute] = value
            else:
                imports.append(
                    LagMacsec.multivalue(node_xpath, attribute, value)
                )
        imports.insert(0, plain)
        return imports, children

    @staticmethod
    def mka_child_imports(lag_xpath, children):
        node_xpath = lag_xpath + "/protocolStack/ethernet[1]/mka[1]"
        imports = []
        for name, attributes in children.items():
            child_xpath = "%s/%s[1]" % (node_xpath, name)
            plain = {"xpath": child_xpath}
            plain_names = LagMacsec._MKA_CHILD_PLAIN[name]
            for attribute, value in attributes.items():
                if attribute in plain_names:
                    plain[attribute] = value
                else:
                    imports.append(
                        LagMacsec.multivalue(child_xpath, attribute, value)
                    )
            if len(plain) > 1:
                imports.insert(0, plain)
        return imports

    # attributes that IxNetwork holds as plain (non multivalue) properties
    _PLAIN = ("txSakPoolSize", "rxSakPoolSize")

    @staticmethod
    def node_imports(lag_xpath, ports):
        """Entries for the macsec node and its SAK pools."""
        node_xpath = lag_xpath + "/protocolStack/ethernet[1]/macsec[1]"
        imports = []
        plain = {"xpath": node_xpath}
        for attribute, value in LagMacsec.node_values(ports).items():
            if attribute in LagMacsec._PLAIN:
                plain[attribute] = value
            else:
                imports.append(
                    LagMacsec.multivalue(node_xpath, attribute, value)
                )
        imports.insert(0, plain)
        return imports

    @staticmethod
    def sak_pool_imports(lag_xpath, ports):
        node_xpath = lag_xpath + "/protocolStack/ethernet[1]/macsec[1]"
        imports = []
        for direction in ("tx", "rx"):
            pool_xpath = "%s/%sSakPool[1]" % (node_xpath, direction)
            for attribute, value in LagMacsec.sak_pool_values(
                ports, direction
            ).items():
                imports.append(
                    LagMacsec.multivalue(pool_xpath, attribute, value)
                )
        return imports
