"""LLR + CBFC scenarios reproduced from the UEC LLR_CBFC regression suite
(UltraEthernet/LLR_CBFC/b2b/26.6) through the snappi Ultra Ethernet model.

Each test needs the two ports cabled back-to-back. LLR runs on both ports;
port "tx" runs the CBFC sender and port "rx" the CBFC receiver.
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
PORTS = ["tx", "rx"]


def credits(packets, size, credit_size, packet_overhead=-4):
    return packets * math.ceil((size + packet_overhead) / float(credit_size))


def configure(
    config,
    credit_size,
    mapping="vlan_pcp_dei",
    credit_mode="per_vc",
    total_credits=None,
    cc_llr_eligible=True,
    cc_timer=None,
):
    """LLR on both ports, CBFC sender on tx and receiver on rx"""
    sender = receiver = None
    for port in PORTS:
        ue = config.ultra_ethernet.add(name="ue_" + port, port_names=[port])
        ue.llr.local_enable = True
        ue.llr.remote_enable = True
        direction = ue.cbfc.sender if port == "tx" else ue.cbfc.receiver
        direction.credit_size = credit_size
        direction.mapping = mapping
        direction.priority = mapping.split("_and_")[0]
        direction.credit_limit.choice = credit_mode
        if total_credits is not None:
            direction.credit_limit.per_port.total_credits = total_credits
        if port == "tx":
            sender = direction
            direction.cc_message.llr_eligible = cc_llr_eligible
            if cc_timer is not None:
                direction.cc_message.timer = cc_timer
        else:
            receiver = direction
    return sender, receiver


def add_vc(direction, lossless, credit_limit=None, **mapping):
    vc = direction.virtual_channels.add()
    if lossless:
        vc.lossless
        if credit_limit is not None:
            vc.lossless.credit_limit = credit_limit
    else:
        vc.best_effort
    if "pcp" in mapping:
        vc.mapping.vlan_pcp_dei.pcp_dei0 = [mapping["pcp"]]
    if "dscp4" in mapping:
        vc.mapping.ipv4_dscp.values = [mapping["dscp4"]]
    if "dscp6" in mapping:
        vc.mapping.ipv6_dscp.values = [mapping["dscp6"]]
    return vc


def impairment(ue_control, name, port, state):
    ue_control("impairment", port_names=[port], impairment=name, state=state)


def run_with_impairment(ue_traffic, ue_control, name):
    """start the impairment once traffic runs: traffic start clears the UE
    counters, and LLR-eligible CC_Updates take LLR sequence numbers too, so an
    impairment started earlier can fire (and be cleared) before any data"""
    ue_traffic.start()
    time.sleep(1)
    impairment(ue_control, name, "tx", "start")
    ue_traffic.wait()
    impairment(ue_control, name, "tx", "stop")


def flow_packets(config):
    return {f.name: f.duration.fixed_packets.packets for f in config.flows}


def wait_for_advance(ue_llr_cbfc_rows, utils):
    def advance():
        rows = ue_llr_cbfc_rows(["llr_transmit_state"])
        return all(
            rows[p].get("llr_transmit_state") == "advance" for p in PORTS
        )

    utils.wait_for(advance, "LLR ADVANCE", timeout_seconds=30)


def assert_vc_credits(ue_vc_rows, expected):
    """every consumed credit is accounted once at both ends and freed"""
    sender_rows = ue_vc_rows("sender_vc_stat", ["tx"])
    receiver_rows = ue_vc_rows("receiver_vc_stat", ["rx"])
    for vc_id, value in expected.items():
        s, r = sender_rows[("tx", vc_id)], receiver_rows[("rx", vc_id)]
        assert s.s_vc_cc == value % CC_MODULO, vc_id
        assert r.r_vc_cc == value % CC_MODULO, vc_id
        assert s.s_vc_cf == value % CF_MODULO, vc_id
        assert r.r_vc_cf == value % CF_MODULO, vc_id
        assert s.excess_credit_free_error is False, vc_id
        assert r.lost_credit_err is False, vc_id
        assert r.credit_limit_exceed_error is False, vc_id


def test_llr_cbfc_mixed_type_b_and_type_d(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_control,
    ue_counters,
    ue_vc_rows,
    ue_llr_cbfc_rows,
    utils,
):
    """[AT-2] lossless non-LLR (Type-B) and lossless LLR-eligible (Type-D)
    flows on separate VCs: a sequence gap is replayed on the LLR path only,
    replays are not charged credits again and both flows are lossless"""
    size, credit_size = 4096, 2048
    config = ue_ports_config
    sender, receiver = configure(config, credit_size)
    for direction in (sender, receiver):
        add_vc(direction, True, pcp=0)
        add_vc(direction, True, pcp=1)
    config.ultra_ethernet[0].impairment.llr_frame_sequence_jump.skip_count = 1
    config.ultra_ethernet[0].impairment.llr_frame_sequence_jump.delta_error = (
        10
    )
    ue_flow(config, "type_b", size=size, seconds=20, pcp=0, llr_eligible=False)
    ue_flow(config, "type_d", size=size, seconds=20, pcp=1, llr_eligible=True)
    packets = flow_packets(config)["type_d"]
    api.set_config(config)
    wait_for_advance(ue_llr_cbfc_rows, utils)

    run_with_impairment(ue_traffic, ue_control, "llr_frame_sequence_jump")

    ue_traffic.assert_no_loss()
    stats = ue_counters()
    assert stats["rx"]["rx_missing_seq"] > 0
    assert stats["tx"]["tx_replay_event"] > 0
    assert stats["tx"]["replayed_packet"] > 0
    per_vc = credits(packets, size, credit_size)
    assert_vc_credits(ue_vc_rows, {0: per_vc, 1: per_vc})


def test_llr_cbfc_force_replay_shared_port_pool(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_control,
    ue_counters,
    ue_vc_rows,
    ue_llr_cbfc_rows,
    utils,
):
    """[AT-4] forced replays while four lossless VCs share a per-port credit
    pool: no VC is charged twice, nothing is lost and rx drops the replayed
    frames as duplicates"""
    size, credit_size = 9000, 2048
    config = ue_ports_config
    sender, receiver = configure(
        config, credit_size, credit_mode="per_port", total_credits=31976
    )
    for direction in (sender, receiver):
        for pcp in range(4):
            add_vc(direction, True, pcp=pcp)
    config.ultra_ethernet[0].impairment.llr_tx_force_replay.skip_count = 500
    for pcp in range(4):
        ue_flow(
            config,
            "vc%d" % pcp,
            size=size,
            rate=5,
            seconds=20,
            pcp=pcp,
            llr_eligible=True,
        )
    packets = flow_packets(config)["vc0"]
    api.set_config(config)
    wait_for_advance(ue_llr_cbfc_rows, utils)

    run_with_impairment(ue_traffic, ue_control, "llr_tx_force_replay")

    ue_traffic.assert_no_loss()
    stats = ue_counters()
    assert stats["tx"]["tx_replay_event"] > 0
    assert stats["rx"]["rx_duplicate_seq"] > 0
    per_vc = credits(packets, size, credit_size)
    assert_vc_credits(ue_vc_rows, {vc: per_vc for vc in range(4)})


@pytest.mark.parametrize("ip", ["ipv4", "ipv6"])
def test_llr_cbfc_dscp_auto_vc_selection(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_counters,
    ue_vc_rows,
    ue_llr_cbfc_rows,
    utils,
    ip,
):
    """[AT-5, AT-6] LLR-eligible flows are mapped by DSCP to 4 lossless and 4
    lossy VCs; lossless VCs are credited exactly, lossy VCs not at all, and
    LLR runs clean"""
    packets, size, credit_size = 5000, 4096, 1024
    config = ue_ports_config
    key = "dscp4" if ip == "ipv4" else "dscp6"
    sender, receiver = configure(config, credit_size, mapping=ip + "_dscp")
    dscps = [0, 8, 16, 24, 32, 40, 48, 56]
    for direction in (sender, receiver):
        for vc_id, dscp in enumerate(dscps):
            add_vc(direction, vc_id < 4, **{key: dscp})
    for vc_id, dscp in enumerate(dscps):
        ue_flow(
            config,
            "vc%d" % vc_id,
            size=size,
            rate=5,
            packets=packets,
            dscp=dscp,
            ipv6=ip == "ipv6",
            llr_eligible=True,
        )
    api.set_config(config)
    wait_for_advance(ue_llr_cbfc_rows, utils)

    ue_traffic.run()
    ue_traffic.assert_no_loss()
    per_vc = credits(packets, size, credit_size)
    assert_vc_credits(ue_vc_rows, {vc: per_vc for vc in range(4)})
    sender_rows = ue_vc_rows("sender_vc_stat", ["tx"])
    for vc_id in range(4, 8):
        assert sender_rows[("tx", vc_id)].s_vc_cc == 0, vc_id
    stats = ue_counters()
    assert stats["tx"]["tx_replay_event"] == 0
    assert stats["tx"]["tx_outstanding_seq"] == 0
    assert stats["tx"]["llr_transmit_state"] == "advance"


def test_llr_cbfc_replay_after_credit_exhaustion(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_control,
    ue_counters,
    ue_vc_rows,
    ue_llr_cbfc_rows,
    utils,
):
    """[AT-1] the receiver returns no credits (drain rate 0), so the sender
    stops at the VC credit limit; a sequence gap near the end of the budget
    is still replayed, because replays are not charged credits.
    CC_Updates are kept out of the LLR sequence so skip_count counts data
    frames only and the gap cannot fire before traffic starts"""
    limit, size, credit_size = 5000, 1024, 1024
    config = ue_ports_config
    sender, receiver = configure(config, credit_size, cc_llr_eligible=False)
    add_vc(sender, True, credit_limit=limit, pcp=3)
    vc = add_vc(receiver, True, credit_limit=limit, pcp=3)
    vc.lossless.drain_rate = 0
    config.ultra_ethernet[0].impairment.llr_frame_sequence_jump.skip_count = (
        limit - 5
    )
    config.ultra_ethernet[0].impairment.llr_frame_sequence_jump.delta_error = 5
    flow = ue_flow(
        config, "f", size=size, packets=limit + 1, pcp=3, llr_eligible=True
    )
    flow.rate.pps = 1000
    api.set_config(config)
    wait_for_advance(ue_llr_cbfc_rows, utils)

    impairment(ue_control, "llr_frame_sequence_jump", "tx", "start")
    ue_traffic.start()
    time.sleep(10)
    flow = ue_traffic.flows()["f"]
    stats = ue_counters()
    s = ue_vc_rows("sender_vc_stat", ["tx"])[("tx", 0)]
    ue_traffic.stop()
    impairment(ue_control, "llr_frame_sequence_jump", "tx", "stop")

    assert s.s_vc_cc == limit
    assert s.s_vc_cf == 0
    assert flow.frames_tx == limit
    assert flow.frames_rx == limit
    assert stats["rx"]["rx_missing_seq"] > 0
    assert stats["tx"]["tx_replay_event"] > 0
    assert stats["tx"]["replayed_packet"] > 0


@pytest.mark.parametrize("cc_llr_eligible", [True, False])
def test_llr_cbfc_cc_update_llr_eligible(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_control,
    ue_counters,
    ue_ixn,
    ue_vc_rows,
    ue_llr_cbfc_rows,
    utils,
    cc_llr_eligible,
):
    """[AT-7, AT-9] LLR-eligible CC_Update packets share the LLR sequence space
    with the data (tx_ok counts them) and are protected by replay; credit
    accounting stays exact across a sequence gap either way"""
    size, credit_size = 2048, 2048
    config = ue_ports_config
    sender, receiver = configure(
        config, credit_size, cc_llr_eligible=cc_llr_eligible, cc_timer=100
    )
    for direction in (sender, receiver):
        for pcp in range(4):
            add_vc(direction, True, pcp=pcp)
    config.ultra_ethernet[0].impairment.llr_frame_sequence_jump.skip_count = (
        1000
    )
    config.ultra_ethernet[0].impairment.llr_frame_sequence_jump.delta_error = 5
    for pcp in range(4):
        ue_flow(
            config,
            "vc%d" % pcp,
            size=size,
            rate=5,
            seconds=20,
            pcp=pcp,
            llr_eligible=True,
        )
    packets = flow_packets(config)["vc0"]
    api.set_config(config)
    assert ue_ixn("tx").CbfcSender.LlrEligible is cc_llr_eligible
    wait_for_advance(ue_llr_cbfc_rows, utils)

    run_with_impairment(ue_traffic, ue_control, "llr_frame_sequence_jump")

    ue_traffic.assert_no_loss()
    stats = ue_counters()
    data = sum(f.frames_tx for f in ue_traffic.flows().values())
    sequenced = stats["tx"]["tx_ok"] - stats["tx"]["replayed_packet"]
    if cc_llr_eligible:
        assert sequenced > data
    else:
        assert sequenced == data
    assert stats["tx"]["tx_replay_event"] > 0
    per_vc = credits(packets, size, credit_size)
    assert_vc_credits(ue_vc_rows, {vc: per_vc for vc in range(4)})
