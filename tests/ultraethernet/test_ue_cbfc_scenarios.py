"""CBFC scenarios reproduced from the UEC CBFC regression suite
(UltraEthernet/CBFC/b2b/26.6) through the snappi Ultra Ethernet model.

Each test needs the two ports cabled back-to-back. Port "tx" runs the CBFC
sender (charges credits) and port "rx" the CBFC receiver (frees credits).
CC counters are 20-bit and CF counters 15-bit cyclic.
"""

import math
import time

import pytest

# needs back-to-back Ultra Ethernet capable ports, which CI does not have
pytestmark = pytest.mark.skip(
    reason="Skipping this test in CI due to setup unavailability"
)

CC_MODULO = 2**20
CF_MODULO = 2**15


def credits(packets, size, credit_size=64, packet_overhead=-4):
    return packets * math.ceil((size + packet_overhead) / float(credit_size))


def add_vc(
    direction,
    lossless,
    pcp=None,
    dscp4=None,
    dscp6=None,
    credit_limit=None,
    drain_rate=None,
):
    vc = direction.virtual_channels.add()
    if lossless:
        if credit_limit is not None:
            vc.lossless.credit_limit = credit_limit
        if drain_rate is not None:
            vc.lossless.drain_rate = drain_rate
        vc.lossless
    else:
        vc.best_effort
    if pcp is not None:
        vc.mapping.vlan_pcp_dei.pcp_dei0 = pcp
    if dscp4 is not None:
        vc.mapping.ipv4_dscp.values = dscp4
    if dscp6 is not None:
        vc.mapping.ipv6_dscp.values = dscp6
    return vc


def cbfc_pair(
    config,
    mapping="vlan_pcp_dei",
    priority=None,
    credit_mode="per_vc",
    generation="all",
    sender=True,
    receiver=True,
):
    """sender on tx and receiver on rx with the same mapping"""
    priority = priority or mapping.split("_and_")[0]
    directions = {}
    for port, role, enabled in (
        ("tx", "sender", sender),
        ("rx", "receiver", receiver),
    ):
        if not enabled:
            continue
        ue = config.ultra_ethernet.add(name="ue_" + port, port_names=[port])
        direction = getattr(ue.cbfc, role)
        direction.mapping = mapping
        direction.priority = priority
        direction.credit_limit.choice = credit_mode
        if role == "sender":
            direction.cc_message.generation = generation
        directions[role] = direction
    return directions.get("sender"), directions.get("receiver")


MAPPING_CASES = {
    # [UeCbfcSenderVLANMappingPerVC / PerPort]
    "vlan_per_vc": dict(
        mapping="vlan_pcp_dei",
        credit_mode="per_vc",
        key="pcp",
        values=([3], [5], [0]),
        ipv6=False,
    ),
    "vlan_per_port": dict(
        mapping="vlan_pcp_dei",
        credit_mode="per_port",
        key="pcp",
        values=([3], [5], [0]),
        ipv6=False,
    ),
    # [UeCbfcSenderDSCPMappingPerVC / PerPort, *RAW]
    "ipv4_dscp_per_vc": dict(
        mapping="ipv4_dscp",
        credit_mode="per_vc",
        key="dscp4",
        values=([10], [20], [0]),
        ipv6=False,
    ),
    "ipv6_dscp_per_port": dict(
        mapping="ipv6_dscp",
        credit_mode="per_port",
        key="dscp6",
        values=([10], [20], [0]),
        ipv6=True,
    ),
}


def _mapped_flows(ue_flow, config, case, packets, size):
    """one flow per VC carrying the VC's PCP or DSCP"""
    for index, values in enumerate(case["values"]):
        kwargs = (
            {"pcp": values[0]} if case["key"] == "pcp" else {"dscp": values[0]}
        )
        ue_flow(
            config,
            "vc%d" % index,
            size=size,
            rate=1,
            packets=packets,
            ipv6=case["ipv6"],
            **kwargs,
        )


@pytest.mark.parametrize("case", MAPPING_CASES)
def test_cbfc_sender_vc_mapping(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_vc_rows,
    case,
):
    """flows are charged to the VC whose VLAN PCP or DSCP mapping matches their
    header (auto VC selection); lossless VCs are credited at both ends and all
    credits are freed"""
    case = MAPPING_CASES[case]
    packets, size = 1000, 1518
    config = ue_ports_config
    sender, receiver = cbfc_pair(
        config, mapping=case["mapping"], credit_mode=case["credit_mode"]
    )
    for direction in (sender, receiver):
        for lossless, values in zip((True, True, False), case["values"]):
            add_vc(direction, lossless, **{case["key"]: values})
    _mapped_flows(ue_flow, config, case, packets, size)
    api.set_config(config)

    ue_traffic.run()
    ue_traffic.assert_no_loss()
    sender_rows = ue_vc_rows("sender_vc_stat", ["tx"])
    receiver_rows = ue_vc_rows("receiver_vc_stat", ["rx"])
    expected = credits(packets, size) % CC_MODULO
    for vc_id in (0, 1):
        s, r = sender_rows[("tx", vc_id)], receiver_rows[("rx", vc_id)]
        assert s.s_vc_cc == expected, vc_id
        assert r.r_vc_cc == expected, vc_id
        assert s.s_vc_cf == expected % CF_MODULO, vc_id
        assert r.r_vc_cf == expected % CF_MODULO, vc_id
        assert s.excess_credit_free_error is False
        assert r.lost_credit_err is False
        assert r.credit_limit_exceed_error is False
    # best effort VCs are not credit controlled
    assert sender_rows[("tx", 2)].s_vc_cc == 0
    assert receiver_rows[("rx", 2)].r_vc_cc == 0


RECEIVER_CASES = {
    # [UeCbfcReceiverVLANMappingPerVC / PerPort]
    "vlan": dict(
        mapping="vlan_pcp_dei", key="pcp", values=([1], [6]), ipv6=False
    ),
    # [UeCbfcReceiverDSCPMappingPerVC / PerPort, *RAW]
    "ipv4_dscp": dict(
        mapping="ipv4_dscp", key="dscp4", values=([12], [46]), ipv6=False
    ),
}


@pytest.mark.parametrize("case", RECEIVER_CASES)
def test_cbfc_receiver_only_classification(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_vc_rows,
    case,
):
    """with no CBFC sender, the receiver still classifies incoming frames to
    its VCs by header and frees the credits"""
    case = RECEIVER_CASES[case]
    packets, size = 1000, 1518
    config = ue_ports_config
    _, receiver = cbfc_pair(config, mapping=case["mapping"], sender=False)
    for values in case["values"]:
        add_vc(receiver, True, **{case["key"]: values})
    _mapped_flows(ue_flow, config, case, packets, size)
    api.set_config(config)

    ue_traffic.run()
    ue_traffic.assert_no_loss()
    rows = ue_vc_rows("receiver_vc_stat", ["rx"])
    expected = credits(packets, size) % CC_MODULO
    for vc_id in (0, 1):
        assert rows[("rx", vc_id)].r_vc_cc == expected, vc_id
        assert rows[("rx", vc_id)].r_vc_cf == expected % CF_MODULO, vc_id


@pytest.mark.xfail(
    strict=True,
    reason="IxNetwork 27.0: with a VLAN + DSCP mapping the receiver "
    "classifies VLAN-tagged frames by VLAN only; DSCP and priority are "
    "ignored",
)
@pytest.mark.parametrize("priority", ["vlan_pcp_dei", "ipv4_dscp"])
def test_cbfc_receiver_priority(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_vc_rows,
    priority,
):
    """[UeCbfcReceiverPriority*] with a VLAN + DSCP mapping, a frame matching
    only one classifier goes to that VC, a frame matching both goes to the VC
    of the priority classifier and a frame matching none is not credited"""
    packets, size = 1000, 512
    config = ue_ports_config
    _, receiver = cbfc_pair(
        config,
        mapping="vlan_pcp_dei_and_ipv4_dscp",
        priority=priority,
        sender=False,
    )
    add_vc(receiver, True, pcp=[1], dscp4=[12])
    add_vc(receiver, True, pcp=[3], dscp4=[22])
    flows = {
        # VC0 by VLAN, VC1 by DSCP: priority decides
        "conflict": dict(pcp=1, dscp=22),
        "vlan_only": dict(pcp=3, dscp=40),
        "dscp_only": dict(pcp=5, dscp=12),
        "no_match": dict(pcp=6, dscp=50),
    }
    for name, headers in flows.items():
        ue_flow(config, name, size=size, rate=1, packets=packets, **headers)
    api.set_config(config)

    ue_traffic.run()
    ue_traffic.assert_no_loss()
    rows = ue_vc_rows("receiver_vc_stat", ["rx"])
    per_flow = credits(packets, size)
    conflict_vc = 0 if priority == "vlan_pcp_dei" else 1
    expected = {0: per_flow, 1: per_flow}
    expected[conflict_vc] += per_flow
    for vc_id, value in expected.items():
        assert rows[("rx", vc_id)].r_vc_cc == value % CC_MODULO, vc_id


def test_cbfc_flow_vc_assignment(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_vc_rows,
):
    """flow.ultra_ethernet.cbfc_vc: auto charges the VC matching the header,
    manual charges the given VC and none bypasses CBFC on the sender. The
    receiver always classifies by header, so a manual VC that does not match
    the header leaves sender and receiver accounting out of step (traffic on
    hardware stalls); the manual flow therefore uses a matching header"""
    packets, size = 1000, 1518
    config = ue_ports_config
    sender, receiver = cbfc_pair(config)
    for direction in (sender, receiver):
        add_vc(direction, True, pcp=[3])
        add_vc(direction, True, pcp=[4])
    ue_flow(config, "auto", size=size, packets=packets, pcp=3, cbfc_vc="auto")
    ue_flow(config, "manual", size=size, packets=packets, pcp=4, cbfc_vc=1)
    ue_flow(config, "none", size=size, packets=packets, pcp=5, cbfc_vc="none")
    api.set_config(config)

    ce = {
        ti.Name: ti.ConfigElement.find().Ue for ti in api._traffic_item.find()
    }
    assert ce["auto"].CbfcVcAssignmentMode == "auto"
    assert ce["manual"].CbfcVcAssignmentMode == "manual"
    assert str(ce["manual"].CbfcManualVcId) == "1"
    assert ce["none"].CbfcVcAssignmentMode == "none"

    ue_traffic.run()
    ue_traffic.assert_no_loss()
    sender_rows = ue_vc_rows("sender_vc_stat", ["tx"])
    receiver_rows = ue_vc_rows("receiver_vc_stat", ["rx"])
    per_flow = credits(packets, size)
    for vc_id in (0, 1):
        assert sender_rows[("tx", vc_id)].s_vc_cc == per_flow, vc_id
        assert receiver_rows[("rx", vc_id)].r_vc_cc == per_flow, vc_id

    config.flows[1].ultra_ethernet.cbfc_vc.manual.vc_id = 5
    with pytest.raises(Exception) as err:
        api.set_config(config)
    assert err.value.args[0] == 400
    assert "vc_id 5" in str(err.value)


@pytest.mark.parametrize("generation", ["vc_0_15", "vc_16_31", "all", "none"])
def test_cbfc_cc_message_generation(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_counters,
    ue_vc_rows,
    generation,
):
    """[UEC_CBFC_*_Type1_Type2_CCMscg, *_CreditRecollection, *_CC_CF]
    CC_Update Type 1 covers VCs 0-15 and Type 2 VCs 16-31; the generation
    option selects which types the sender emits. On hardware CF updates (credit
    freeing) are independent of the CC type, so every VC is still credited"""
    packets, size = 1000, 1518
    config = ue_ports_config
    sender, receiver = cbfc_pair(config, generation=generation)
    for direction in (sender, receiver):
        for vc_id in range(32):
            if vc_id in (0, 16):
                add_vc(direction, True, pcp=[0 if vc_id == 0 else 1])
            else:
                add_vc(direction, False)
    ue_flow(config, "vc0", size=size, packets=packets, pcp=0)
    ue_flow(config, "vc16", size=size, packets=packets, pcp=1)
    api.set_config(config)

    ue_traffic.run()
    ue_traffic.assert_no_loss()
    stats = ue_counters()
    type1 = generation in ("vc_0_15", "all")
    type2 = generation in ("vc_16_31", "all")
    assert (stats["tx"]["cbfc_tx_cc_update_type_1"] > 0) is type1
    assert (stats["tx"]["cbfc_tx_cc_update_type_2"] > 0) is type2
    assert (stats["rx"]["cbfc_rx_cc_update_type_1"] > 0) is type1
    assert (stats["rx"]["cbfc_rx_cc_update_type_2"] > 0) is type2

    sender_rows = ue_vc_rows("sender_vc_stat", ["tx"])
    receiver_rows = ue_vc_rows("receiver_vc_stat", ["rx"])
    per_flow = credits(packets, size)
    for vc_id in (0, 16):
        s, r = sender_rows[("tx", vc_id)], receiver_rows[("rx", vc_id)]
        assert s.s_vc_cc == per_flow, vc_id
        assert r.r_vc_cc == per_flow, vc_id
        assert r.r_vc_cf == per_flow % CF_MODULO, vc_id
        assert s.s_vc_cf == per_flow % CF_MODULO, vc_id


@pytest.mark.parametrize("matching", [True, False])
def test_cbfc_cc_company_id(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_counters,
    matching,
):
    """[UECBFCCCID] the receiver only accepts CC_Update messages carrying the
    expected company id; CF updates flow either way"""
    config = ue_ports_config
    sender, receiver = cbfc_pair(config)
    sender.cc_message.company_id = "FB7BCB"
    receiver.cc_message.expected_company_id = (
        "FB7BCB" if matching else "ABCDEF"
    )
    for direction in (sender, receiver):
        add_vc(direction, True, pcp=[0])
    ue_flow(config, "f", packets=1000, pcp=0)
    api.set_config(config)

    ue_traffic.run()
    stats = ue_counters()
    assert stats["tx"]["cbfc_tx_cc_update_type_1"] > 0
    assert stats["tx"]["cbfc_tx_cc_update_type_2"] > 0
    assert (stats["rx"]["cbfc_rx_cc_update_type_1"] > 0) is matching
    assert (stats["rx"]["cbfc_rx_cc_update_type_2"] > 0) is matching
    assert stats["rx"]["cbfc_tx_cf_update_ctl_os"] > 0
    assert stats["tx"]["cbfc_rx_cf_update_ctl_os"] > 0


def test_cbfc_cc_timer_and_spacing_checks(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_counters,
):
    """[UECBFCCcMsgTimer] CC_Update spacing at the receiver follows the sender
    timer; a receiver max spacing below the timer is flagged"""
    timer = 200
    config = ue_ports_config
    sender, receiver = cbfc_pair(config, generation="vc_0_15")
    sender.cc_message.timer = timer
    receiver.cc_message.cc_min_spacing = 10
    receiver.cc_message.cc_max_spacing = 20000
    for direction in (sender, receiver):
        add_vc(direction, True, pcp=[0])
    ue_flow(config, "f", seconds=3, rate=1, pcp=0)
    api.set_config(config)

    ue_traffic.run()
    stats = ue_counters()["rx"]
    assert stats["cbfc_rx_cc_update_type_1"] > 0
    assert stats["cbfc_rx_cc_update_spacing_min"] >= timer * 0.9
    assert stats["cbfc_rx_cc_update_spacing_min_error"] == 0
    assert stats["cbfc_rx_cc_update_spacing_max_error"] == 0

    receiver.cc_message.cc_max_spacing = timer // 2
    api.set_config(config)
    ue_traffic.run()
    stats = ue_counters()["rx"]
    assert stats["cbfc_rx_cc_update_spacing_max_error"] > 0


@pytest.mark.parametrize("o_codes", [(6, 6), (3, 8)])
def test_cbfc_phy_o_code(
    api,
    ue_ports_config,
    ue_counters,
    ue_vc_rows,
    o_codes,
):
    """[UECBFCPhyOCode] CF_Update CtlOS are only accepted when both ends use
    the same O-code"""
    config = ue_ports_config
    sender, receiver = cbfc_pair(config)
    for direction in (sender, receiver):
        add_vc(direction, True, pcp=[0])
    for ue, o_code in zip(config.ultra_ethernet, o_codes):
        ue.phy.o_code = o_code
    api.set_config(config)

    before = ue_vc_rows("sender_vc_stat", ["tx"])[
        ("tx", 0)
    ].received_cf_update_count
    start = ue_counters()
    time.sleep(5)
    end = ue_counters()
    after = ue_vc_rows("sender_vc_stat", ["tx"])[
        ("tx", 0)
    ].received_cf_update_count
    match = o_codes[0] == o_codes[1]
    assert (
        end["rx"]["cbfc_tx_cf_update_ctl_os"]
        > start["rx"]["cbfc_tx_cf_update_ctl_os"]
    )
    received = (
        end["tx"]["cbfc_rx_cf_update_ctl_os"]
        - start["tx"]["cbfc_rx_cf_update_ctl_os"]
    )
    assert (received > 0) is match
    assert (after > before) is match


SIZE_CASES = [(32, -4), (56, 0), (128, 16), (256, -16), (2048, 127)]


@pytest.mark.parametrize("credit_size,overhead", SIZE_CASES)
def test_cbfc_credit_size_and_packet_overhead(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_vc_rows,
    credit_size,
    overhead,
):
    """[UEC_CBFC_cellSizePktOverhaed*] every frame is charged
    ceil((size + packet_overhead) / credit_size) credits at both ends"""
    packets = 500
    config = ue_ports_config
    sender, receiver = cbfc_pair(config)
    for direction in (sender, receiver):
        direction.credit_size = credit_size
        direction.packet_overhead = overhead
        add_vc(direction, True, pcp=[0])
    # 64-byte frames are charged as more than 68 bytes by IxNetwork 27.0, so
    # exact accounting is checked from 128 bytes up
    sizes = (128, 1518, 9000)
    for size in sizes:
        ue_flow(config, "f%d" % size, size=size, packets=packets, pcp=0)
    api.set_config(config)

    ue_traffic.run()
    ue_traffic.assert_no_loss()
    expected = sum(credits(packets, s, credit_size, overhead) for s in sizes)
    s = ue_vc_rows("sender_vc_stat", ["tx"])[("tx", 0)]
    r = ue_vc_rows("receiver_vc_stat", ["rx"])[("rx", 0)]
    assert s.s_vc_cc == expected % CC_MODULO
    assert r.r_vc_cc == expected % CC_MODULO
    assert s.s_vc_cf == expected % CF_MODULO


def test_cbfc_credit_limit_exceeded_and_clear(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_control,
    ue_vc_rows,
):
    """[UEC_CBFC_PerVC_CreditExceededLimitError] a sender allowed more credits
    than the receiver's limit, against a slow receiver, makes the receiver
    latch credit-limit-exceeded; once drained, clear_receiver_errors resets
    the latched flag (it does not clear a condition that still holds)"""
    config = ue_ports_config
    sender, receiver = cbfc_pair(config, generation="vc_0_15")
    add_vc(sender, True, pcp=[0], credit_limit=50000)
    add_vc(receiver, True, pcp=[0], credit_limit=1000, drain_rate=10)
    ue_flow(config, "f", size=1518, rate=20, packets=200000, pcp=0)
    api.set_config(config)

    ue_traffic.run()
    time.sleep(3)
    r = ue_vc_rows("receiver_vc_stat", ["rx"])[("rx", 0)]
    assert r.credit_limit_exceed_error is True
    # drained: every consumed credit has been freed
    assert r.r_vc_cf == r.r_vc_cc % CF_MODULO
    assert abs(r.drain_rate_actual - 10) <= 0.5

    ue_control("cbfc", state="clear_receiver_errors")
    r = ue_vc_rows("receiver_vc_stat", ["rx"])[("rx", 0)]
    assert r.credit_limit_exceed_error is False


def test_cbfc_lost_credit(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_control,
    ue_vc_rows,
):
    """[UEC_CBFC_*_LostCreditError] restarting the sender while the receiver
    holds credits (drain rate 0) resets the sender's counters, so the
    receiver reports lost credits and the VC goes into error"""
    packets, size = 100, 1518
    held = credits(packets, size)
    config = ue_ports_config
    sender, receiver = cbfc_pair(config, generation="vc_0_15")
    add_vc(sender, True, pcp=[0], credit_limit=held)
    add_vc(receiver, True, pcp=[0], credit_limit=held, drain_rate=0)
    ue_flow(config, "f", size=size, packets=packets, pcp=0)
    api.set_config(config)

    ue_traffic.run()
    s = ue_vc_rows("sender_vc_stat", ["tx"])[("tx", 0)]
    r = ue_vc_rows("receiver_vc_stat", ["rx"])[("rx", 0)]
    assert s.s_vc_cc == held
    assert r.r_vc_cc == held
    assert r.r_vc_cf == 0
    assert r.lost_credit_err is False

    ue_control("cbfc", state="sender_disable", ultra_ethernet_names=["ue_tx"])
    time.sleep(5)
    ue_control("cbfc", state="sender_enable", ultra_ethernet_names=["ue_tx"])
    time.sleep(5)
    s = ue_vc_rows("sender_vc_stat", ["tx"])[("tx", 0)]
    r = ue_vc_rows("receiver_vc_stat", ["rx"])[("rx", 0)]
    assert s.s_vc_cc == 0
    assert r.r_vc_cc == held
    assert r.lost_credit_err is True
    assert r.vc_status == "Error"


CF_DROP_CASES = {
    # [UEC_CBFC_PerPort_TxCtlOS_CFUpdate_Pause] the receiver drops its CF
    "tx_drop_at_receiver": ("tx_ctl_os_drop", "rx"),
    # [UEC_CBFC_PerVC_RxCtlOS_CFUpdate_Pause] the sender drops incoming CF
    "rx_drop_at_sender": ("rx_ctl_os_drop", "tx"),
}


@pytest.mark.parametrize("case", CF_DROP_CASES)
def test_cbfc_cf_update_drop(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_control,
    ue_vc_rows,
    case,
):
    """without CF_Update the sender gets no credits back and the lossless flow
    pauses at the credit limit; it resumes without loss once CF flows again"""
    name, port = CF_DROP_CASES[case]
    config = ue_ports_config
    sender, receiver = cbfc_pair(config)
    add_vc(sender, True, pcp=[0], credit_limit=1000)
    add_vc(receiver, True, pcp=[0], credit_limit=1000)
    for ue in config.ultra_ethernet:
        getattr(ue.impairment, name).cf = True
    ue_flow(config, "f", size=1518, rate=1, pcp=0)
    api.set_config(config)

    def tx_frames():
        return ue_traffic.flows()["f"].frames_tx

    def wait_frames(stalled, timeout=30):
        """poll until the flow stalls (or moves again); CF changes take a few
        seconds to show and flow stats refresh slower than the poll, so a
        stall needs the count unchanged over several polls"""
        end = time.time() + timeout
        last, same = tx_frames(), 0
        while time.time() < end:
            time.sleep(2)
            current = tx_frames()
            same = same + 1 if current == last else 0
            if stalled and same >= 3:
                return current
            if not stalled and current != last:
                return current
            last = current
        raise AssertionError(
            "flow did not %s" % ("stall" if stalled else "resume")
        )

    ue_traffic.start()
    time.sleep(2)
    ue_control("impairment", port_names=[port], impairment=name, state="start")
    paused = wait_frames(stalled=True)
    received = ue_vc_rows("sender_vc_stat", ["tx"])[
        ("tx", 0)
    ].received_cf_update_count
    time.sleep(3)
    assert tx_frames() == paused
    assert (
        ue_vc_rows("sender_vc_stat", ["tx"])[
            ("tx", 0)
        ].received_cf_update_count
        == received
    )
    ue_control("impairment", port_names=[port], impairment=name, state="stop")
    assert wait_frames(stalled=False) > paused
    ue_traffic.stop()
    ue_traffic.assert_no_loss()


def test_cbfc_drain_rate(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_vc_rows,
):
    """[UEC_CBFC_*_DrainRate] the receiver applies the configured drain rate
    (reported only where set); a drain rate of 0 frees no credits, so the
    sender stops at the VC credit limit"""
    limit, size = 5000, 1024
    config = ue_ports_config
    sender, receiver = cbfc_pair(config)
    sender.credit_size = receiver.credit_size = 1024
    add_vc(sender, True, pcp=[0], credit_limit=limit)
    add_vc(sender, True, pcp=[1], credit_limit=limit)
    add_vc(receiver, True, pcp=[0], credit_limit=limit, drain_rate=0)
    add_vc(receiver, True, pcp=[1], credit_limit=limit, drain_rate=50)
    ue_flow(config, "starved", size=size, rate=1, packets=limit * 4, pcp=0)
    api.set_config(config)

    rows = ue_vc_rows("receiver_vc_stat", ["rx"])
    assert rows[("rx", 0)].drain_rate_actual == 0
    # rounded to the implementation granularity (50 -> 51.2)
    assert abs(rows[("rx", 1)].drain_rate_actual - 50) <= 2.5

    ue_traffic.start()
    time.sleep(5)
    flow = ue_traffic.flows()["starved"]
    s = ue_vc_rows("sender_vc_stat", ["tx"])[("tx", 0)]
    ue_traffic.stop()
    assert flow.frames_tx == limit
    assert s.s_vc_cc == limit
    assert s.s_vc_cf == 0


def test_cbfc_lossless_and_lossy_vcs(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_vc_rows,
):
    """[UEC_CBFC_PerVC_LosslessLossy_FixedDuration,
    UEC_CBFC_PerPort_LosslessLossy_Continuous] 4 lossless and 8 best-effort VCs
    loaded together near line rate: lossless VCs lose nothing and their
    credits balance"""
    config = ue_ports_config
    sender, receiver = cbfc_pair(config)
    # 12 PCP/DEI combinations, VC0..VC3 lossless
    combos = [(pcp, dei) for dei in (0, 1) for pcp in range(8)][:12]
    for direction in (sender, receiver):
        for vc_id, (pcp, dei) in enumerate(combos):
            vc = add_vc(direction, vc_id < 4)
            setattr(vc.mapping.vlan_pcp_dei, "pcp_dei%d" % dei, [pcp])
    for vc_id, (pcp, dei) in enumerate(combos):
        ue_flow(
            config,
            "vc%d" % vc_id,
            size=4096,
            rate=8,
            seconds=5,
            pcp=pcp,
            dei=dei,
        )
    api.set_config(config)

    ue_traffic.run(timeout=300)
    flows = ue_traffic.flows()
    sender_rows = ue_vc_rows("sender_vc_stat", ["tx"])
    receiver_rows = ue_vc_rows("receiver_vc_stat", ["rx"])
    for vc_id in range(4):
        flow = flows["vc%d" % vc_id]
        assert flow.frames_rx == flow.frames_tx, vc_id
        expected = credits(flow.frames_tx, 4096) % CC_MODULO
        assert sender_rows[("tx", vc_id)].s_vc_cc == expected, vc_id
        assert receiver_rows[("rx", vc_id)].r_vc_cc == expected, vc_id
        assert receiver_rows[("rx", vc_id)].credit_limit_exceed_error is False
