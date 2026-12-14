"""Hardware-free unit tests for MACsec on LAG member ports
(lags[].ports[].macsec). See docs/HW_MACSEC_LAG_PLAN.md.

They assert on validation and on the ImportConfig payload built by
LagMacsec, no IxNetwork server is needed.
"""

import pytest
import snappi

from snappi_ixnetwork.device.lag_macsec import LagMacsec, MACSEC_OVERHEAD
from snappi_ixnetwork.device.macsec import Macsec
from snappi_ixnetwork.device.macsec_hw import MacsecHw
from snappi_ixnetwork.exceptions import SnappiIxnException

SAK128 = "f123456789abcdef0123456789abcdef"
SAK256 = SAK128 + SAK128


def _lag(config=None, name="lag1", ports=2, cipher="gcm_aes_128", sak=None):
    config = config or snappi.Api().config()
    lag = config.lags.add()
    lag.name = name
    lag.protocol.choice = "lacp"
    for i in range(ports):
        port = lag.ports.add()
        port.port_name = "%s_p%d" % (name, i + 1)
        port.ethernet.name = "%s_eth%d" % (name, i + 1)
        port.ethernet.mac = "00:00:00:00:00:1%d" % (i + 1)
        _macsec(port, "%s_secy%d" % (name, i + 1), cipher, sak, i)
    return config, lag


def _macsec(port, name, cipher="gcm_aes_128", sak=None, index=0):
    secy = port.macsec.secure_entity
    secy.name = name
    secy.data_plane.choice = "encapsulation"
    crypto = secy.data_plane.encapsulation.crypto_engine
    crypto.choice = "encrypt_decrypt"
    crypto.encrypt_decrypt.hardware_acceleration.choice = "inline_crypto"
    secy.key_generation_protocol.choice = "static_key"
    static_key = secy.key_generation_protocol.static_key
    static_key.cipher_suite = cipher
    sak = sak or (SAK128 if "128" in cipher else SAK256)
    for side in (static_key.tx, static_key.rx):
        sc = side.secure_channels.add()
        for i in range(2):
            s = sc.saks.add()
            s.sak = sak[:-1] + str(index + i)
            s.ssci = "0000000a"
            s.salt = "00000000000000000000000b"
    static_key.tx.secure_channels[0].system_id = "00:00:00:00:00:0%d" % (
        index + 1
    )
    static_key.tx.secure_channels[0].port_id = index + 1
    static_key.rx.secure_channels[0].dut_sci_system_id = (
        "00:00:00:00:00:2%d" % (index + 1)
    )
    static_key.rx.secure_channels[0].dut_sci_port_id = index + 1
    return secy


def _rejects(config, text):
    with pytest.raises(SnappiIxnException) as excinfo:
        LagMacsec.validate(config)
    assert excinfo.value.status_code == 400
    assert text in str(excinfo.value), str(excinfo.value)


# ----------------------------------------------------------------------
# accepted
# ----------------------------------------------------------------------


def test_valid_two_port_lag_accepted():
    config, _ = _lag()
    LagMacsec.validate(config)


def test_lag_without_macsec_unchanged():
    config = snappi.Api().config()
    lag = config.lags.add()
    lag.name = "lag1"
    lag.ports.add().port_name = "p1"
    LagMacsec.validate(config)
    assert not LagMacsec.has_macsec(lag)


def test_speed_100g_accepted_and_unset_accepted():
    config, lag = _lag()
    layer1 = config.layer1.add()
    layer1.name = "l1"
    layer1.port_names = [p.port_name for p in lag.ports]
    layer1.speed = "speed_100_gbps"
    LagMacsec.validate(config)


# ----------------------------------------------------------------------
# structure
# ----------------------------------------------------------------------


def test_macsec_on_some_ports_only_rejected():
    config, lag = _lag()
    lag.ports.add().port_name = "lag1_p3"
    _rejects(config, "lag1_p3")


def test_software_engine_rejected():
    config, lag = _lag()
    crypto = lag.ports[
        1
    ].macsec.secure_entity.data_plane.encapsulation.crypto_engine
    crypto.encrypt_decrypt.hardware_acceleration.choice = "none"
    _rejects(config, "software MACsec")


def test_missing_secure_entity_rejected():
    config, lag = _lag()
    bare = lag.ports.add()
    bare.port_name = "lag1_p3"
    bare.ethernet.name = "lag1_eth3"
    bare.macsec.exclude_protocols.choice = "none"
    _rejects(config, "secure_entity is missing")


def test_no_encapsulation_rejected():
    config, lag = _lag()
    lag.ports[0].macsec.secure_entity.data_plane.choice = "no_encapsulation"
    _rejects(config, "no_encapsulation")


def test_duplicate_ethernet_name_rejected():
    config, lag = _lag()
    lag.ports[1].ethernet.name = lag.ports[0].ethernet.name
    _rejects(config, "share ethernet name")


# ----------------------------------------------------------------------
# data plane limits
# ----------------------------------------------------------------------


def test_replay_protection_rejected():
    config, lag = _lag()
    rx = lag.ports[0].macsec.secure_entity.data_plane.encapsulation.rx
    rx.replay_protection = True
    _rejects(config, "replay_protection")


def test_validate_frames_strict_rejected():
    config, lag = _lag()
    rx = lag.ports[0].macsec.secure_entity.data_plane.encapsulation.rx
    rx.validate_frames.choice = "strict"
    _rejects(config, "validate_frames strict")


def test_validate_frames_check_accepted():
    config, lag = _lag()
    rx = lag.ports[0].macsec.secure_entity.data_plane.encapsulation.rx
    rx.validate_frames.choice = "check"
    LagMacsec.validate(config)


def test_member_speed_unsupported_rejected():
    config, lag = _lag()
    layer1 = config.layer1.add()
    layer1.name = "l1"
    layer1.port_names = [lag.ports[0].port_name]
    layer1.speed = "speed_10_gbps"
    _rejects(config, "supported only with speed_50_gbps")


@pytest.mark.parametrize(
    "speed",
    ["speed_50_gbps", "speed_100_gbps", "speed_200_gbps", "speed_400_gbps"],
)
def test_member_speed_supported_accepted(speed):
    config, lag = _lag()
    layer1 = config.layer1.add()
    layer1.name = "l1"
    layer1.port_names = [lag.ports[0].port_name]
    layer1.speed = speed
    LagMacsec.validate(config)


def test_sak_length_must_match_cipher():
    config, lag = _lag(cipher="gcm_aes_256", sak=SAK128)
    _rejects(config, "hex digits")


def test_missing_tx_secure_channel_rejected():
    config, lag = _lag()
    static_key = lag.ports[
        0
    ].macsec.secure_entity.key_generation_protocol.static_key
    static_key.tx.secure_channels.clear()
    _rejects(config, "static_key.tx needs one secure channel")


# ----------------------------------------------------------------------
# uniformity (LAG level values)
# ----------------------------------------------------------------------


def test_rekey_mode_must_match():
    config, lag = _lag()
    static_key = lag.ports[
        1
    ].macsec.secure_entity.key_generation_protocol.static_key
    static_key.tx.rekey_mode.choice = "timer_based"
    static_key.tx.rekey_mode.timer_based.choice = "continuous"
    _rejects(config, "rekey mode differs")


def test_sak_count_must_match():
    config, lag = _lag()
    static_key = lag.ports[
        1
    ].macsec.secure_entity.key_generation_protocol.static_key
    static_key.tx.secure_channels[0].saks.add().sak = SAK128
    _rejects(config, "tx SAK count differs")


def test_lacp_exclusion_must_match():
    config, lag = _lag()
    exclude = lag.ports[0].macsec.exclude_protocols
    exclude.choice = "per_protocol"
    exclude.per_protocol.lacp = True
    _rejects(config, "exclude_protocols lacp differs")


# ----------------------------------------------------------------------
# conflicts
# ----------------------------------------------------------------------


def test_device_macsec_on_lag_with_lag_macsec_rejected():
    config, lag = _lag()
    device = config.devices.add()
    device.name = "d1"
    eth = device.ethernets.add()
    eth.name = "d1_eth"
    eth.connection.choice = "lag_name"
    eth.connection.lag_name = lag.name
    iface = device.macsec.ethernet_interfaces.add()
    iface.eth_name = eth.name
    iface.secure_entity.name = "d1_secy"
    _rejects(config, "LAG macsec is already configured")


def test_per_port_options_macsec_on_lag_member_rejected():
    config, lag = _lag()
    per_port = config.options.per_port_options.add()
    per_port.port_name = lag.ports[0].port_name
    per_port.protocols.add().choice = "macsec"
    _rejects(config, "does not apply to LAG ports")


# ----------------------------------------------------------------------
# mapping
# ----------------------------------------------------------------------


def _mv(imports, attribute):
    for item in imports:
        xpath = item.get("xpath", "")
        if "macsec[1] %s']" % attribute in xpath:
            return item.get("values", item.get("value"))
    raise AssertionError("%s not in imports" % attribute)


def test_node_values_are_lists_only_when_members_differ():
    config, lag = _lag()
    imports = LagMacsec.node_imports("/lag[1]", lag.ports)
    assert imports[0] == {
        "xpath": "/lag[1]/protocolStack/ethernet[1]/macsec[1]",
        "txSakPoolSize": 2,
        "rxSakPoolSize": 2,
    }
    assert _mv(imports, "cipherSuite") == "aes128"
    assert _mv(imports, "systemId") == [
        "00:00:00:00:00:01",
        "00:00:00:00:00:02",
    ]
    assert _mv(imports, "portId") == [1, 2]
    assert _mv(imports, "dutSciMac") == [
        "00:00:00:00:00:21",
        "00:00:00:00:00:22",
    ]
    assert _mv(imports, "includeSci") is True
    assert _mv(imports, "excludedProtocols") == ""


def test_lacp_exclusion_maps_to_excluded_protocols():
    config, lag = _lag()
    for port in lag.ports:
        port.macsec.exclude_protocols.choice = "per_protocol"
        port.macsec.exclude_protocols.per_protocol.lacp = True
    imports = LagMacsec.node_imports("/lag[1]", lag.ports)
    assert _mv(imports, "excludedProtocols") == "lacp"


def test_sak_pool_is_member_port_major():
    config, lag = _lag()
    imports = LagMacsec.sak_pool_imports("/lag[1]", lag.ports)
    tx = [i for i in imports if "txSakPool[1] txSak128" in i["xpath"]][0]
    assert tx["values"] == [
        SAK128[:-1] + "0",
        SAK128[:-1] + "1",
        SAK128[:-1] + "1",
        SAK128[:-1] + "2",
    ]
    assert not [i for i in imports if "Ssci" in i["xpath"]]


def test_xpn_cipher_adds_ssci_and_salt():
    config, lag = _lag(cipher="gcm_aes_xpn_256")
    imports = LagMacsec.sak_pool_imports("/lag[1]", lag.ports)
    names = " ".join(i["xpath"] for i in imports)
    for attr in (
        "txSak256",
        "txSsci",
        "txSalt",
        "rxSak256",
        "rxSsci",
        "rxSalt",
    ):
        assert attr in names


def test_l23_protocol_import_names_macsec():
    imports = LagMacsec.l23_protocol_imports("/lag[1]")
    assert imports == [
        {
            "xpath": "/multivalue[@source = '/lag[1]/lagMode lagL23Protocol']/singleValue",
            "value": "macsec",
        }
    ]


def test_timer_rekey_is_lag_level():
    config, lag = _lag()
    for port in lag.ports:
        rekey = (
            port.macsec.secure_entity.key_generation_protocol.static_key.tx.rekey_mode
        )
        rekey.choice = "timer_based"
        rekey.timer_based.choice = "continuous"
        rekey.timer_based.interval = 120
    imports = LagMacsec.node_imports("/lag[1]", lag.ports)
    assert _mv(imports, "rekeyMode") == "timerBased"
    assert _mv(imports, "rekeyBehaviour") == "rekeyContinuous"
    assert _mv(imports, "periodicRekeyInterval") == 120


# ----------------------------------------------------------------------
# per port globals
# ----------------------------------------------------------------------


def test_lag_member_ports_get_global_defaults():
    config, lag = _lag()
    settings = MacsecHw.port_settings(config)
    assert set(settings) == {lag.name}
    attrs = settings[lag.name]
    assert attrs["RxSecTagOffset"] == 12
    assert attrs["MaxCaCount"] == "macsecmaxcaone"
    assert attrs["TypeOfCa"] == "pairwiseca"
    assert attrs["MaxDutTxScPerCa"] == 1
    assert attrs["RxScIdentifyingField"] == "rxscidentifyingfieldscisystemid"


def test_lag_without_macsec_has_no_global_settings():
    config = snappi.Api().config()
    lag = config.lags.add()
    lag.name = "lag1"
    lag.ports.add().port_name = "p1"
    assert MacsecHw.port_settings(config) == {}


# ----------------------------------------------------------------------
# push sequence in Lag._macsec_config (mocked IxNetwork)
# ----------------------------------------------------------------------


def _lag_object(config, macsec_nodes=1):
    from unittest.mock import MagicMock
    from snappi_ixnetwork.lag import Lag

    api = MagicMock()
    api.special_char.side_effect = lambda n: n
    lag = Lag(api)
    lag._lags_config = config.lags
    lag._ixn_lag = MagicMock()
    lag._ixn_lag.find.return_value.ProtocolStack.find.return_value.Ethernet.find.return_value.Macsec.find.return_value = [
        object()
    ] * macsec_nodes
    lag._select_lags = lambda: {
        l.name: {"xpath": "/lag[%d]" % (i + 1)}
        for i, l in enumerate(config.lags)
    }
    pushed = []
    lag._import = lambda imports: pushed.append(imports) or True
    return lag, pushed


def test_push_order_protocol_then_node_then_pools():
    config, _ = _lag()
    lag, pushed = _lag_object(config)
    lag._macsec_config()
    assert len(pushed) == 3
    assert "lagL23Protocol" in pushed[0][0]["xpath"]
    assert pushed[1][0]["xpath"].endswith("ethernet[1]/macsec[1]")
    assert all("SakPool[1]" in i["xpath"] for i in pushed[2])


def test_push_skips_lags_without_macsec():
    config = snappi.Api().config()
    plain = config.lags.add()
    plain.name = "plain"
    plain.ports.add().port_name = "p1"
    lag, pushed = _lag_object(config)
    lag._macsec_config()
    assert pushed == []


def test_missing_node_after_protocol_import_is_a_500():
    config, _ = _lag()
    lag, pushed = _lag_object(config, macsec_nodes=0)
    with pytest.raises(SnappiIxnException) as excinfo:
        lag._macsec_config()
    assert excinfo.value.status_code == 500
    assert len(pushed) == 1


def test_rejected_import_is_a_500():
    config, _ = _lag()
    lag, pushed = _lag_object(config)
    lag._import = lambda imports: False
    with pytest.raises(SnappiIxnException) as excinfo:
        lag._macsec_config()
    assert excinfo.value.status_code == 500


# ----------------------------------------------------------------------
# flows over LAG MACsec (L7)
# ----------------------------------------------------------------------


def _device_on_lag(config, lag, name="d1"):
    device = config.devices.add()
    device.name = name
    eth = device.ethernets.add()
    eth.name = name + "_eth"
    eth.connection.choice = "lag_name"
    eth.connection.lag_name = lag.name
    ip = eth.ipv4_addresses.add()
    ip.name = name + "_ip"
    ip.address = "1.1.1.1"
    return device


def _flow(config, name="f1"):
    flow = config.flows.add()
    flow.name = name
    flow.packet.ethernet()
    flow.packet.macsec()
    flow.packet.ipv4()
    return flow


def test_device_flow_over_lag_macsec_accepted_with_multi_member_note():
    config, lag = _lag()
    _device_on_lag(config, lag)
    flow = _flow(config)
    flow.tx_rx.choice = "device"
    flow.tx_rx.device.tx_names = ["d1_ip"]
    flow.tx_rx.device.rx_names = ["d1_ip"]
    LagMacsec.validate(config)
    assert LagMacsec.validate_flows(config) == ["lag1"]


def test_single_member_lag_flow_has_no_note():
    config, lag = _lag(ports=1)
    _device_on_lag(config, lag)
    flow = _flow(config)
    flow.tx_rx.choice = "device"
    flow.tx_rx.device.tx_names = ["d1_ip"]
    flow.tx_rx.device.rx_names = ["d1_ip"]
    assert LagMacsec.validate_flows(config) == []


def test_port_flow_with_macsec_header_on_lag_member_rejected():
    config, lag = _lag()
    flow = _flow(config)
    flow.tx_rx.choice = "port"
    flow.tx_rx.port.tx_name = lag.ports[0].port_name
    flow.tx_rx.port.rx_name = "other"
    with pytest.raises(SnappiIxnException) as excinfo:
        LagMacsec.validate_flows(config)
    assert excinfo.value.status_code == 400
    assert "Use device endpoints connected to the lag" in str(excinfo.value)


def test_flow_without_macsec_header_ignored():
    config, lag = _lag()
    flow = config.flows.add()
    flow.name = "plain"
    flow.packet.ethernet()
    flow.tx_rx.choice = "port"
    flow.tx_rx.port.tx_name = lag.ports[0].port_name
    flow.tx_rx.port.rx_name = "other"
    assert LagMacsec.validate_flows(config) == []


def test_two_macsec_headers_rejected():
    config, lag = _lag()
    flow = _flow(config)
    flow.packet.macsec()
    flow.tx_rx.choice = "device"
    flow.tx_rx.device.tx_names = ["x"]
    flow.tx_rx.device.rx_names = ["y"]
    with pytest.raises(SnappiIxnException) as excinfo:
        LagMacsec.validate_flows(config)
    assert "more than one macsec header" in str(excinfo.value)


# ----------------------------------------------------------------------
# MKA on LAG (L5)
# ----------------------------------------------------------------------

CAK128 = "0123456789abcdef0123456789abcdef"


def _mka(port, index=0, psks=2):
    key = port.macsec.secure_entity.key_generation_protocol
    key.choice = "mka"
    kay = key.mka
    kay.name = "kay%d" % index
    kay.basic.key_derivation_function = "aes_cmac_128"
    for i in range(psks):
        psk = kay.basic.key_source.psks.add()
        psk.cak_name = "cak-%d-%d" % (index, i)
        psk.cak_value = CAK128[:-1] + str(index + i)
    tx = kay.tx.secure_channels.add()
    tx.name = "tx%d" % index
    tx.system_id = "00:00:00:00:00:0%d" % (index + 1)
    tx.port_id = index + 1
    kay.basic.actor_priority = 16 + index
    return kay


def _mka_lag(ports=2, psks=2):
    config, lag = _lag(ports=ports)
    for i, port in enumerate(lag.ports):
        _mka(port, i, psks)
    return config, lag


def test_valid_mka_lag_accepted():
    config, _ = _mka_lag()
    LagMacsec.validate(config)


def test_mixed_key_generation_protocols_rejected():
    config, lag = _lag()
    _mka(lag.ports[1], 1)
    _rejects(config, "use different key_generation_protocol")


def test_mka_without_psk_rejected():
    config, lag = _mka_lag(psks=0)
    _rejects(config, "MKA has no PSK")


def test_mka_more_than_ten_psks_rejected():
    config, lag = _mka_lag(psks=11)
    _rejects(config, "greater than supported value 10")


def test_mka_needs_one_tx_secure_channel():
    config, lag = _mka_lag()
    lag.ports[
        0
    ].macsec.secure_entity.key_generation_protocol.mka.tx.secure_channels.add()
    _rejects(config, "exactly one Tx secure channel")


def test_mka_life_time_must_match():
    config, lag = _mka_lag()
    kay = lag.ports[1].macsec.secure_entity.key_generation_protocol.mka
    kay.basic.mka_life_time = 12
    _rejects(config, "MKA mka_life_time differs")


def test_mka_psk_count_must_match():
    config, lag = _mka_lag()
    kay = lag.ports[1].macsec.secure_entity.key_generation_protocol.mka
    psk = kay.basic.key_source.psks.add()
    psk.cak_name = "extra"
    psk.cak_value = CAK128
    _rejects(config, "MKA PSK count differs")


def test_mka_key_derivation_function_must_match():
    config, lag = _mka_lag()
    kay = lag.ports[1].macsec.secure_entity.key_generation_protocol.mka
    kay.basic.key_derivation_function = "aes_cmac_256"
    _rejects(config, "MKA key_derivation_function differs")


def test_mka_rekey_mode_must_match():
    config, lag = _mka_lag()
    kay = lag.ports[1].macsec.secure_entity.key_generation_protocol.mka
    kay.basic.rekey_mode.choice = "timer_based"
    kay.basic.rekey_mode.timer_based.choice = "continuous"
    _rejects(config, "MKA rekey_mode differs")


def test_mka_lag_names_both_protocols():
    imports = LagMacsec.l23_protocol_imports("/lag[1]", mka=True)
    assert imports[0]["value"] == "macsec mka"


def test_mka_node_per_member_values_become_lists():
    config, lag = _mka_lag()
    imports, children = LagMacsec.mka_imports("/lag[1]", lag.ports)
    node = "/lag[1]/protocolStack/ethernet[1]/mka[1]"
    assert imports[0]["xpath"] == node
    # same on both members: plain value
    assert imports[0]["keyType"] == "psk"
    assert imports[0]["cakCount"] == 2
    assert imports[0]["mkaLifeTime"] == 6
    # differs: list in member order
    priority = [i for i in imports if "keyServerPriority" in i["xpath"]][0]
    assert priority["values"] == [16, 17]
    assert "keyServerPriority" not in imports[0]


def _entry(imports, node, attribute):
    """The multivalue entry that writes attribute on node."""
    source = "/multivalue[@source = '%s %s']" % (node, attribute)
    found = [i for i in imports if i["xpath"].startswith(source + "/")]
    assert len(found) == 1, "%s not written as a multivalue" % attribute
    return found[0]


MKA_NODE = "/lag[1]/protocolStack/ethernet[1]/mka[1]"
MKA_PLAIN = {
    "mkaLifeTime",
    "keyType",
    "cakCount",
    "rekeyMode",
    "rekeyBehaviour",
    "periodicRekeyInterval",
}


def test_mka_shared_values_are_written_as_multivalues():
    """QA 2026-12-08: IxNetwork ignores a plain value for a multivalue
    attribute, so only the six plain attributes may be in the node entry."""
    config, lag = _mka_lag()
    for port in lag.ports:
        kay = port.macsec.secure_entity.key_generation_protocol.mka
        kay.basic.key_derivation_function = "aes_cmac_256"
        kay.basic.actor_priority = 20
        kay.key_server.cipher_suite = "gcm_aes_256"
        kay.key_server.confidentialty_offset = (
            "confidentiality_offset_30_octets"
        )
    imports, _ = LagMacsec.mka_imports("/lag[1]", lag.ports)
    plain = imports[0]
    assert plain["xpath"] == MKA_NODE
    assert set(plain) - {"xpath"} <= MKA_PLAIN
    expected = {
        "keyDerivationFunction": "aescmac256",
        "cipherSuite": "aes256",
        "confidentialityOffset": "confidentialityoffset30octets",
        "keyServerPriority": 20,
    }
    for attribute, value in expected.items():
        entry = _entry(imports, MKA_NODE, attribute)
        assert entry["xpath"].endswith("/singleValue")
        assert entry["value"] == value
    # no multivalue attribute is left in the plain entry
    assert plain["keyType"] == "psk"


def test_mka_single_member_children_are_multivalues():
    config, lag = _mka_lag(ports=1, psks=1)
    _, children = LagMacsec.mka_imports("/lag[1]", lag.ports)
    pushed = LagMacsec.mka_child_imports("/lag[1]", children)
    cak = MKA_NODE + "/cakCache[1]"
    tx = MKA_NODE + "/txChannels[1]"
    # children values are always lists (member port major), one entry here
    assert _entry(pushed, cak, "cakName")["values"] == ["cak-0-0"]
    assert _entry(pushed, cak, "cakValue128")["values"] == [CAK128[:-1] + "0"]
    assert _entry(pushed, tx, "systemId")["values"] == ["00:00:00:00:00:01"]
    assert _entry(pushed, tx, "portId")["values"] == [1]
    plain = [i for i in pushed if "multivalue" not in i["xpath"]]
    for entry in plain:
        assert set(entry) - {"xpath"} <= {"overlappingKeys"}


def test_mka_children_are_member_port_major():
    config, lag = _mka_lag()
    _, children = LagMacsec.mka_imports("/lag[1]", lag.ports)
    cak = children["cakCache"]
    assert cak["cakName"] == [
        "cak-0-0",
        "cak-0-1",
        "cak-1-0",
        "cak-1-1",
    ]
    assert cak["cakValue128"][0] == CAK128[:-1] + "0"
    assert "cakValue256" not in cak
    assert cak["overlappingKeys"] is False
    tx = children["txChannels"]
    assert tx["systemId"] == ["00:00:00:00:00:01", "00:00:00:00:00:02"]
    assert tx["portId"] == [1, 2]
    pushed = LagMacsec.mka_child_imports("/lag[1]", children)
    assert any("cakCache[1] cakName" in i["xpath"] for i in pushed)
    assert any("txChannels[1] systemId" in i["xpath"] for i in pushed)


def test_mka_macsec_node_has_no_static_key_values():
    config, lag = _mka_lag()
    imports = LagMacsec.node_imports("/lag[1]", lag.ports)
    text = " ".join(i["xpath"] for i in imports)
    for attr in ("cipherSuite", "systemId", "dutSciMac", "SakPool"):
        assert attr not in text
    assert "endStation" in text
    assert imports[0] == {
        "xpath": "/lag[1]/protocolStack/ethernet[1]/macsec[1]"
    }


def test_mka_push_order():
    config, _ = _mka_lag()
    lag, pushed = _lag_object(config)
    lag._ixn_lag.find.return_value.ProtocolStack.find.return_value.Ethernet.find.return_value.Mka.find.return_value = [
        object()
    ]
    lag._macsec_config()
    assert len(pushed) == 4
    assert pushed[0][0]["value"] == "macsec mka"
    assert pushed[1][0]["xpath"].endswith("macsec[1]")
    assert pushed[2][0]["xpath"].endswith("mka[1]")
    assert all("mka[1]/" in i["xpath"] for i in pushed[3])
    assert not any("SakPool" in i["xpath"] for p in pushed for i in p)


def test_missing_mka_node_is_a_500():
    config, _ = _mka_lag()
    lag, pushed = _lag_object(config)
    lag._ixn_lag.find.return_value.ProtocolStack.find.return_value.Ethernet.find.return_value.Mka.find.return_value = (
        []
    )
    with pytest.raises(SnappiIxnException) as excinfo:
        lag._macsec_config()
    assert excinfo.value.status_code == 500
    assert "mka node" in str(excinfo.value)


def test_mka_per_port_settings_include_lag():
    from snappi_ixnetwork.device.mka import Mka

    config, lag = _mka_lag()
    assert Mka.port_settings(config) == {lag.name: {"EtherType": "888e"}}
    instances = Mka._instances(config)
    assert [name for name, _ in instances] == [lag.name, lag.name]


def test_mka_eapol_type_must_match_within_lag():
    from snappi_ixnetwork.device.mka import Mka

    config, lag = _mka_lag()
    kay = lag.ports[1].macsec.secure_entity.key_generation_protocol.mka
    kay.basic.eapol_ethernet_type = "88ff"
    with pytest.raises(SnappiIxnException) as excinfo:
        Mka.port_settings(config)
    assert "eapol_ethernet_type" in str(excinfo.value)


# ----------------------------------------------------------------------
# metrics (L6)
# ----------------------------------------------------------------------


def _metrics(config):
    from unittest.mock import MagicMock
    from snappi_ixnetwork.protocolmetrics import ProtocolMetrics

    api = MagicMock()
    api.snappi_config = config
    return ProtocolMetrics(api), api


def test_member_names_in_port_order():
    config, lag = _lag()
    assert LagMacsec.member_names(config) == {
        "lag1": [("lag1_p1", "lag1_secy1"), ("lag1_p2", "lag1_secy2")]
    }


def test_member_names_skip_lags_without_macsec():
    config = snappi.Api().config()
    plain = config.lags.add()
    plain.name = "plain"
    plain.ports.add().port_name = "p1"
    assert LagMacsec.member_names(config) == {}


def test_member_kay_names_only_for_mka():
    config, lag = _lag()
    assert LagMacsec.member_names(config, "kay") == {}
    config, lag = _mka_lag()
    assert LagMacsec.member_names(config, "kay") == {
        "lag1": [("lag1_p1", "kay0"), ("lag1_p2", "kay1")]
    }


def test_row_resolved_by_device_number():
    members = LagMacsec.member_names(_lag()[0])
    row = {"Device Group": "lag1", "Device#": "2"}
    assert LagMacsec.resolve_metric_row(row, members) == "lag1_secy2"
    row = {"Device Group": "lag1", "Device#": 1}
    assert LagMacsec.resolve_metric_row(row, members) == "lag1_secy1"


def test_row_resolved_by_port_column_first():
    members = LagMacsec.member_names(_lag()[0])
    row = {"Device Group": "other", "Port": "lag1_p2", "Device#": "1"}
    assert LagMacsec.resolve_metric_row(row, members) == "lag1_secy2"


def test_row_with_unknown_device_number_is_not_resolved():
    members = LagMacsec.member_names(_lag()[0])
    for number in ("3", "0", "x", None):
        row = {"Device Group": "lag1", "Device#": number}
        assert LagMacsec.resolve_metric_row(row, members) is None
    assert (
        LagMacsec.resolve_metric_row({"Device Group": "d9"}, members) is None
    )


def test_single_member_row_needs_no_device_number():
    members = LagMacsec.member_names(_lag(ports=1)[0])
    row = {"Device Group": "lag1"}
    assert LagMacsec.resolve_metric_row(row, members) == "lag1_secy1"


def test_metrics_device_rows_are_not_renamed():
    config, lag = _lag()
    _device_on_lag(config, lag, name="d1")
    metrics, _ = _metrics(config)
    members = metrics._lag_members("macsec_hw")
    row = {"Device Group": "d1", "Port": "lag1_p1", "Device#": "1"}
    assert metrics._resolve_lag_row(dict(row), members) == row


def test_metrics_lag_row_renamed_when_no_device_has_that_name():
    config, lag = _lag()
    metrics, api = _metrics(config)
    members = metrics._lag_members("macsec_hw")
    row = metrics._resolve_lag_row(
        {"Device Group": "lag1", "Device#": "2"}, members
    )
    assert row["Device Group"] == "lag1_secy2"


def test_metrics_warns_when_a_lag_row_cannot_be_resolved():
    config, lag = _lag()
    metrics, api = _metrics(config)
    members = metrics._lag_members("macsec_hw")
    row = metrics._resolve_lag_row(
        {"Device Group": "lag1", "Device#": "9"}, members
    )
    assert row["Device Group"] == "lag1"
    assert api.warning.called


def test_metrics_requested_names_select_the_lag():
    config, lag = _lag()
    metrics, _ = _metrics(config)
    metrics.device_names = ["lag1_secy2"]
    assert list(metrics._lag_members("macsec_hw")) == ["lag1"]
    metrics.device_names = ["unrelated"]
    assert metrics._lag_members("macsec_hw") == {}


def test_metrics_lag_member_ports_are_looked_up_for_requested_names():
    config, lag = _lag()
    metrics, _ = _metrics(config)
    metrics.device_names = ["lag1_secy1"]
    members = metrics._lag_members("macsec_hw")
    assert metrics._port_names_from_devices(members) == [
        "lag1_p1",
        "lag1_p2",
    ]


def test_metrics_lag_only_config_uses_the_hardware_view():
    config, lag = _lag()
    metrics, _ = _metrics(config)
    assert metrics._macsec_view_keys() == ["macsec_hw"]


def test_metrics_no_macsec_keeps_software_view():
    config = snappi.Api().config()
    metrics, _ = _metrics(config)
    assert metrics._macsec_view_keys() == ["macsec"]


def test_metrics_dedupes_rows_by_name():
    from snappi_ixnetwork.protocolmetrics import ProtocolMetrics

    rows = [
        {"name": "a", "in_pkts_ok": 1},
        {"name": "a", "in_pkts_ok": 9},
        {"name": "b", "in_pkts_ok": 2},
    ]
    assert ProtocolMetrics._dedupe_rows(rows) == [rows[0], rows[2]]


def test_metrics_default_names_include_lag_secure_entities():
    config, lag = _lag()
    metrics, _ = _metrics(config)
    row = {}
    data = {"Device Group": "lag1_secy1", "Status": "up"}
    metrics._set_result_value(row, data, "session_state", "Status", str)
    assert row == {"session_state": "up"}


# ----------------------------------------------------------------------
# per member flow metadata (L7)
# ----------------------------------------------------------------------

_META = "MacsecHw.header.lagMemberPortsMetadata.lagMemberPortMetadata."
_LEAVES = [
    "lagMemberPortId",
    "scIndex",
    "confEnabled",
    "tci.ver",
    "tci.es",
    "tci.sc",
    "tci.scb",
    "tci.e",
    "tci.c",
    "sci.sysid",
    "sci.portid",
]


def _macsec_stack(levels=1, n=1):
    """A MacsecHw stack as IxNetwork returns it (customer config layout)."""
    base = "/traffic/trafficItem[1]/configElement[1]/stack[@alias = '%s']"
    fields = []
    counter = 0
    for leaf in [
        "secTag.metadata.scIndex",
        "secTag.sci.sysid",
        "secTag.sci.portid",
    ]:
        counter += 1
        fields.append(
            _field("MacsecHw.header.%s-%d" % (leaf, counter), counter)
        )
    for _ in range(levels):
        for leaf in _LEAVES:
            counter += 1
            fields.append(_field("%s%s-%d" % (_META, leaf, counter), counter))
    return {"xpath": base % ("MacsecHw-%d" % n), "field": fields}


def _field(alias, number):
    return {
        "xpath": "/traffic/trafficItem[1]/configElement[1]/stack[@alias = "
        "'MacsecHw-2']/field[@alias = '%s']" % alias,
        "href": "/api/v1/sessions/1/ixnetwork/field/%d" % number,
    }


def _traffic(config):
    from unittest.mock import MagicMock
    from snappi_ixnetwork.trafficitem import TrafficItem

    item = TrafficItem.__new__(TrafficItem)
    item._config = config
    item._api = MagicMock()
    item.logger = MagicMock()
    return item


def _macsec_flow_config(ports=2, mka=False):
    config, lag = _mka_lag(ports) if mka else _lag(ports=ports)
    _device_on_lag(config, lag)
    flow = _flow(config)
    flow.tx_rx.choice = "device"
    flow.tx_rx.device.tx_names = ["d1_ip"]
    flow.tx_rx.device.rx_names = ["d1_ip"]
    return config, lag, flow


def test_meta_levels_found_in_order():
    from snappi_ixnetwork.trafficitem import TrafficItem

    levels = TrafficItem._lag_meta_levels(_macsec_stack(levels=2))
    assert len(levels) == 2
    assert list(levels[0]) == _LEAVES
    assert levels[1]["lagMemberPortId"]["href"].endswith("/15")


def test_meta_levels_none_without_member_fields():
    from snappi_ixnetwork.trafficitem import TrafficItem

    assert TrafficItem._lag_meta_levels(_macsec_stack(levels=0)) == []


def test_member_flow_metadata_static_key():
    config, lag, _ = _macsec_flow_config()
    meta = LagMacsec.member_flow_metadata(lag)
    assert [m["lagMemberPortId"] for m in meta] == [0, 1]
    assert [m["scIndex"] for m in meta] == [0, 1]
    assert [m["confEnabled"] for m in meta] == [1, 1]
    assert [m["sci.sysid"] for m in meta] == [
        "00:00:00:00:00:01",
        "00:00:00:00:00:02",
    ]
    assert [m["sci.portid"] for m in meta] == [1, 2]


def test_member_flow_metadata_confidentiality_off():
    config, lag, _ = _macsec_flow_config()
    for port in lag.ports:
        key = port.macsec.secure_entity.key_generation_protocol.static_key
        key.confidentiality = False
    meta = LagMacsec.member_flow_metadata(lag)
    assert [m["confEnabled"] for m in meta] == [0, 0]


def test_member_flow_metadata_mka():
    config, lag, _ = _macsec_flow_config(mka=True)
    meta = LagMacsec.member_flow_metadata(lag)
    assert [m["confEnabled"] for m in meta] == [1, 1]
    assert [m["sci.portid"] for m in meta] == [1, 2]
    for port in lag.ports:
        kay = port.macsec.secure_entity.key_generation_protocol.mka
        kay.key_server.confidentialty_offset = "no_confidentiality"
    assert [m["confEnabled"] for m in LagMacsec.member_flow_metadata(lag)] == [
        0,
        0,
    ]


def test_flow_lag_resolves_the_transmitting_lag():
    config, lag, flow = _macsec_flow_config()
    assert LagMacsec.flow_lag(config, flow).name == "lag1"


def test_flow_lag_none_for_port_flow_and_headerless_flow():
    config, lag, flow = _macsec_flow_config()
    plain = config.flows.add()
    plain.name = "plain"
    plain.packet.ethernet()
    plain.tx_rx.choice = "device"
    plain.tx_rx.device.tx_names = ["d1_ip"]
    plain.tx_rx.device.rx_names = ["d1_ip"]
    assert LagMacsec.flow_lag(config, plain) is None
    port_flow = _flow(config, "pf")
    port_flow.tx_rx.choice = "port"
    port_flow.tx_rx.port.tx_name = "x"
    assert LagMacsec.flow_lag(config, port_flow) is None


def test_flow_from_two_macsec_lags_rejected():
    config, lag, flow = _macsec_flow_config()
    _, lag2 = _lag(config, name="lag2")
    _device_on_lag(config, lag2, name="d2")
    flow.tx_rx.device.tx_names = ["d1_ip", "d2_ip"]
    with pytest.raises(SnappiIxnException) as excinfo:
        LagMacsec.flow_lag(config, flow)
    assert excinfo.value.status_code == 400
    assert "only one is supported" in str(excinfo.value)


def test_single_member_lag_flow_keeps_ixnetwork_values():
    config, lag, flow = _macsec_flow_config(ports=1)
    assert _traffic(config)._lag_flow_members(flow) is None


def test_member_fields_set_per_level():
    config, lag, flow = _macsec_flow_config()
    traffic = _traffic(config)
    members = traffic._lag_flow_members(flow)
    fields = traffic._lag_member_fields(_macsec_stack(levels=2), members, "f1")
    assert len(fields) == 2 * 5
    values = {f["xpath"].split("alias = '")[-1][:-2]: f for f in fields}
    ids = [
        f["singleValue"]
        for key, f in values.items()
        if "lagMemberPortId" in key
    ]
    assert ids == ["0", "1"]
    assert all(f["valueType"] == "singleValue" for f in fields)
    assert all(f["auto"] is False for f in fields)
    # TCI bits are left at IxNetwork defaults
    assert not [k for k in values if "tci" in k]


def test_member_fields_level_count_mismatch_is_a_500():
    config, lag, flow = _macsec_flow_config()
    traffic = _traffic(config)
    members = traffic._lag_flow_members(flow)
    with pytest.raises(SnappiIxnException) as excinfo:
        traffic._lag_member_fields(_macsec_stack(levels=1), members, "f1")
    assert excinfo.value.status_code == 500
    assert "1 lagMemberPortMetadata levels" in str(excinfo.value)


def _ixn_item(stack):
    return [
        {
            "configElement": [
                {
                    "xpath": "/traffic/trafficItem[1]/configElement[1]",
                    "stack": [stack],
                }
            ]
        }
    ]


def test_levels_added_when_ixnetwork_has_fewer():
    config, lag, flow = _macsec_flow_config()
    traffic = _traffic(config)
    two = _macsec_stack(levels=2)
    traffic._select_stacks = lambda xpath: [two]
    item = _ixn_item(_macsec_stack(levels=1))
    traffic._ensure_lag_member_levels(item)
    traffic._api._request.assert_called_once_with(
        "POST",
        "/api/v1/sessions/1/ixnetwork/field/4/operations/addlevel",
        {"arg1": "/api/v1/sessions/1/ixnetwork/field/4"},
    )
    assert item[0]["configElement"][0]["stack"] == [two]


def test_levels_not_added_when_already_present():
    config, lag, flow = _macsec_flow_config()
    traffic = _traffic(config)
    traffic._select_stacks = lambda xpath: 1 / 0
    traffic._ensure_lag_member_levels(_ixn_item(_macsec_stack(levels=2)))
    traffic._api._request.assert_not_called()


def test_levels_untouched_for_single_member_lag():
    config, lag, flow = _macsec_flow_config(ports=1)
    traffic = _traffic(config)
    traffic._ensure_lag_member_levels(_ixn_item(_macsec_stack(levels=1)))
    traffic._api._request.assert_not_called()


def test_missing_macsec_hw_stack_is_a_500():
    config, lag, flow = _macsec_flow_config()
    traffic = _traffic(config)
    item = _ixn_item({"xpath": "x/stack[@alias = 'ethernet-1']", "field": []})
    with pytest.raises(SnappiIxnException) as excinfo:
        traffic._ensure_lag_member_levels(item)
    assert excinfo.value.status_code == 500
    assert "did not add a MacsecHw header" in str(excinfo.value)


# ----------------------------------------------------------------------
# a device is connected to a LAG by lag_name or by naming it in port_name
# ----------------------------------------------------------------------


def test_device_connected_by_port_name_is_found_on_the_lag():
    config, lag = _lag()
    device = _device_on_lag(config, lag)
    connection = device.ethernets[0].connection
    connection.choice = "port_name"
    connection.port_name = lag.name
    flow = _flow(config)
    flow.tx_rx.choice = "device"
    flow.tx_rx.device.tx_names = ["d1_ip"]
    flow.tx_rx.device.rx_names = ["d1_ip"]
    assert LagMacsec.flow_lag(config, flow).name == "lag1"
    assert LagMacsec.validate_flows(config) == ["lag1"]


def test_device_macsec_conflict_found_with_port_name_connection():
    config, lag = _lag()
    device = _device_on_lag(config, lag)
    connection = device.ethernets[0].connection
    connection.choice = "port_name"
    connection.port_name = lag.name
    iface = device.macsec.ethernet_interfaces.add()
    iface.eth_name = device.ethernets[0].name
    iface.secure_entity.name = "d1_secy"
    _rejects(config, "LAG macsec is already configured")


def test_device_on_a_plain_port_is_not_taken_for_a_lag():
    config, lag = _lag()
    device = _device_on_lag(config, lag)
    connection = device.ethernets[0].connection
    connection.choice = "port_name"
    connection.port_name = "some_port"
    assert LagMacsec._endpoint_lags(config) == {}


def test_requested_values_reads_multivalue_entries_of_one_node():
    config, lag = _mka_lag()
    imports, _ = LagMacsec.mka_imports("/lag[1]", lag.ports)
    requested = LagMacsec.requested_values(imports, MKA_NODE)
    assert requested["keyDerivationFunction"] == "aescmac128"
    assert requested["keyServerPriority"] == [16, 17]
    assert "keyType" not in requested
    assert LagMacsec.requested_values(imports, "/lag[2]/x") == {}


def test_unapplied_reports_values_that_differ():
    requested = {
        "keyDerivationFunction": "aescmac256",
        "keyServerPriority": [16, 17],
        "cipherSuite": "aes256",
        "mkaVersion": 1,
    }
    read = {
        "keyDerivationFunction": ["aescmac128", "aescmac128"],
        "keyServerPriority": ["16", "17"],
        "cipherSuite": ["AES256", "aes256"],
    }
    messages = LagMacsec.unapplied(requested, read)
    assert len(messages) == 1
    assert "keyDerivationFunction" in messages[0]
    assert "aescmac128" in messages[0]


def test_unapplied_ignores_unreadable_and_mismatched_length():
    assert LagMacsec.unapplied({"a": [1, 2]}, {}) == []
    assert LagMacsec.unapplied({"a": [1, 2, 3]}, {"a": ["1", "2"]}) == []


def test_lag_warns_when_a_value_is_not_applied():
    from snappi_ixnetwork.lag import Lag

    class Prop(object):
        def __init__(self, values):
            self.Values = values

    class Node(object):
        KeyDerivationFunction = Prop(["aescmac128", "aescmac128"])
        CipherSuite = Prop(["aes256", "aes256"])

    class Api(object):
        def __init__(self):
            self.warnings = []

        def warning(self, message):
            self.warnings.append(message)

    lag = Lag.__new__(Lag)
    lag._api = Api()
    requested = [
        LagMacsec.multivalue(MKA_NODE, "keyDerivationFunction", "aescmac256"),
        LagMacsec.multivalue(MKA_NODE, "cipherSuite", "aes256"),
    ]
    lag._warn_unapplied("lag1", Node(), MKA_NODE, requested)
    assert len(lag._api.warnings) == 1
    assert "lag1" in lag._api.warnings[0]
    assert "keyDerivationFunction" in lag._api.warnings[0]


# ----------------------------------------------------------------------
# device Ethernet MTU over LAG members with MACsec
# ----------------------------------------------------------------------
def _device(config, lag_name, mtu=None, name="dev1"):
    device = config.devices.add()
    device.name = name
    eth = device.ethernets.add()
    eth.name = name + "_eth"
    eth.connection.choice = "lag_name"
    eth.connection.lag_name = lag_name
    if mtu is not None:
        eth.mtu = mtu
    return eth


def _member_mtu(lag, *mtus):
    for port, mtu in zip(lag.ports, mtus):
        port.ethernet.mtu = mtu


def test_mtu_default_unchanged():
    # 1500 - 32 is below the device default, so nothing is raised
    config, lag = _lag()
    eth = _device(config, "lag1")
    assert LagMacsec.device_mtu(config, eth) == 1500


def test_mtu_raised_to_member_minus_overhead():
    config, lag = _lag()
    _member_mtu(lag, 9100, 9100)
    eth = _device(config, "lag1")
    assert LagMacsec.device_mtu(config, eth) == 9100 - MACSEC_OVERHEAD


def test_mtu_device_larger_than_member_is_kept():
    config, lag = _lag()
    _member_mtu(lag, 2000, 2000)
    eth = _device(config, "lag1", mtu=9000)
    assert LagMacsec.device_mtu(config, eth) == 9000


def test_mtu_is_max_of_device_and_member():
    config, lag = _lag()
    _member_mtu(lag, 9100, 9100)
    eth = _device(config, "lag1", mtu=1500)
    assert LagMacsec.device_mtu(config, eth) == 9068
    eth.mtu = 9068
    assert LagMacsec.device_mtu(config, eth) == 9068
    eth.mtu = 9069
    assert LagMacsec.device_mtu(config, eth) == 9069


def test_mtu_uses_smallest_member():
    config, lag = _lag(ports=3)
    _member_mtu(lag, 9100, 4000, 9100)
    eth = _device(config, "lag1")
    assert LagMacsec.device_mtu(config, eth) == 4000 - MACSEC_OVERHEAD


def test_mtu_ignores_members_without_macsec():
    config, lag = _lag()
    _member_mtu(lag, 9100, 9100)
    plain = lag.ports.add()
    plain.port_name = "lag1_plain"
    plain.ethernet.name = "lag1_plain_eth"
    plain.ethernet.mac = "00:00:00:00:00:19"
    plain.ethernet.mtu = 1500
    eth = _device(config, "lag1")
    assert LagMacsec.device_mtu(config, eth) == 9100 - MACSEC_OVERHEAD


def test_mtu_lag_without_macsec_unchanged():
    config = snappi.Api().config()
    lag = config.lags.add()
    lag.name = "lag1"
    lag.protocol.choice = "lacp"
    port = lag.ports.add()
    port.port_name = "p1"
    port.ethernet.name = "e1"
    port.ethernet.mac = "00:00:00:00:00:11"
    port.ethernet.mtu = 9100
    eth = _device(config, "lag1")
    assert LagMacsec.device_mtu(config, eth) == 1500


def test_mtu_ethernet_not_on_lag_unchanged():
    config, lag = _lag()
    _member_mtu(lag, 9100, 9100)
    eth = _device(config, "lag1", mtu=1400)
    eth.connection.choice = "port_name"
    eth.connection.port_name = "some_port"
    assert LagMacsec.device_mtu(config, eth) == 1400


def test_mtu_only_the_connected_lag_counts():
    config, lag1 = _lag(name="lag1")
    _, lag2 = _lag(config, name="lag2")
    _member_mtu(lag1, 9100, 9100)
    _member_mtu(lag2, 3000, 3000)
    eth = _device(config, "lag2")
    assert LagMacsec.device_mtu(config, eth) == 3000 - MACSEC_OVERHEAD


def test_mtu_ethernet_config_sets_ixn_value():
    from snappi_ixnetwork.device.interface import Ethernet
    from snappi_ixnetwork.device.base import MultiValue

    config, lag = _lag()
    _member_mtu(lag, 9100, 9100)
    eth = _device(config, "lag1")

    class _Api:
        snappi_config = config

    class _Ngpf:
        api = _Api()
        ether_v4gateway_map = {}

        def set_device_info(self, *args):
            pass

        def is_ip_restricted(self, name):
            return False

    ixn_dg = {}
    Ethernet(_Ngpf()).config(eth, ixn_dg)
    ixn_eth = ixn_dg["ethernet"][0]
    assert isinstance(ixn_eth["mtu"], MultiValue)
    assert ixn_eth["mtu"].value == 9068
