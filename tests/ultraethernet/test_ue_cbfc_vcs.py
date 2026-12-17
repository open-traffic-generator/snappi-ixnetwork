import time

import pytest

# needs back-to-back Ultra Ethernet capable ports, which CI does not have
pytestmark = pytest.mark.skip(
    reason="Skipping this test in CI due to setup unavailability"
)

CC_MODULO = 2**20
CF_MODULO = 2**15

# vc index: (lossless?, PCP values with DEI=0)
VCS = {
    0: (True, [3]),
    1: (True, [4]),
    2: (True, [5]),
    3: (True, [6]),
    4: (False, [0, 1, 2, 7]),
}


def _expand(mapping):
    """IxNetwork reports VC mappings as ranges, e.g. "(0-2),7" -> {0,1,2,7}"""
    values = set()
    for part in mapping.replace("(", "").replace(")", "").split(","):
        part = part.strip()
        if "-" in part:
            start, end = part.split("-")
            values.update(range(int(start), int(end) + 1))
        elif part:
            values.add(int(part))
    return values


def _add_vcs(direction, credit_limit=1000):
    for lossless, pcps in VCS.values():
        vc = direction.virtual_channels.add()
        if lossless:
            vc.lossless.credit_limit = credit_limit
        else:
            vc.best_effort
        vc.mapping.vlan_pcp_dei.pcp_dei0 = pcps


def test_ue_cbfc_vc_config(api, ue_b2b_config, ue_ixn, ue_control, ue_metrics):
    """
    Per-VC CBFC with 4 lossless VCs (the platform maximum) and one
    best-effort VC on both directions of both ports. Validates the
    sender/receiver/VC config, VC metrics rows and CBFC control.
    Does not need traffic to pass between the ports.
    """
    config = ue_b2b_config
    ue = config.ultra_ethernet.add(name="ue", port_names=["tx", "rx"])
    sender = ue.cbfc.sender
    sender.credit_limit.choice = "per_vc"
    sender.credit_size = 128
    sender.packet_overhead = 0
    cc = sender.cc_message
    cc.generation = "auto"
    cc.timer = 200
    cc.company_id = "fb7bcb"
    cc.source_address = "00:00:00:00:00:aa"
    cc.destination_address = "01:80:c2:00:00:02"
    _add_vcs(sender)

    receiver = ue.cbfc.receiver
    receiver.credit_limit.per_port.total_credits = 500000
    receiver.credit_size = 128
    receiver.packet_overhead = 0
    receiver.cc_message.expected_company_id = "FB7BCB"
    receiver.cc_message.cc_min_spacing = 10
    receiver.cc_message.cc_max_spacing = 20000
    _add_vcs(receiver)

    api.set_config(config)

    for port_name in ("tx", "rx"):
        ixn_ue = ue_ixn(port_name)
        ixn_sender = ixn_ue.CbfcSender
        assert ixn_sender.Enable is True
        assert ixn_sender.VcCount == len(VCS)
        assert ixn_sender.CreditMode == "perVC"
        assert ixn_sender.CellSize == "128"
        assert ixn_sender.PktOverhead == 0
        assert ixn_sender.Protocol == ["vlan"]
        assert ixn_sender.Priority == "vlanPcpDei"
        assert ixn_sender.CcMsgTimer == 200
        assert ixn_sender.CcCID == "FB7BCB"
        assert ixn_sender.CcSrcMACAddress.upper() == "00:00:00:00:00:AA"
        assert ixn_sender.CcDestMACAddress.upper() == "01:80:C2:00:00:02"
        # generation=auto: lossless VCs only in 0..15 -> type 1 only
        assert ixn_sender.EnableCCType1Msg is True
        assert ixn_sender.EnableCCType2Msg is False

        ixn_receiver = ixn_ue.CbfcReceiver
        assert ixn_receiver.Enable is True
        assert ixn_receiver.VcCount == len(VCS)
        assert ixn_receiver.CreditMode == "perPort"
        assert ixn_receiver.TotalCredit == 500000
        assert ixn_receiver.ExpectedccCID == "FB7BCB"
        assert ixn_receiver.EnableCCMinSpacing is True
        assert ixn_receiver.CcMinSpacing == 10
        assert ixn_receiver.EnableCCMaxSpacing is True
        assert ixn_receiver.CcMaxSpacing == 20000

        l1 = api._vport.find(Name="^%s$" % port_name).L1Config
        l1_port = getattr(l1, l1.CurrentType[0].upper() + l1.CurrentType[1:])
        assert l1_port.EnableCreditBasedFlowControl is True

        for ixn_direction, per_vc in (
            (ixn_sender, True),
            (ixn_receiver, False),
        ):
            vcs = ixn_direction.Vc.find()
            assert len(vcs) == len(VCS)
            for vc in vcs:
                lossless, pcps = VCS[vc.VcId]
                assert vc.VcMode == ("lossLess" if lossless else "bestEffort")
                assert _expand(vc.VcVlanPcpMappingDEI0) == set(pcps)
                if per_vc and lossless:
                    assert vc.VcCreditLimit == 1000
                if not per_vc and lossless:
                    # unset drain_rate: receiver frees buffers at line rate
                    assert vc.VcDrainRate == 100

    for choice, direction in (
        ("sender_vc_stat", "sender_vc"),
        ("receiver_vc_stat", "receiver_vc"),
    ):
        rows = ue_metrics(choice)
        assert len(rows) == 2 * len(VCS)
        for row in rows:
            # informational, implementation specific (IxNetwork: Operational)
            assert row.vc_status
            # drain_rate_actual is reported only for a configured drain_rate
            assert row.get("drain_rate_actual") is None

    rows = ue_metrics("sender_vc_stat", column_names=["s_vc_cc"])
    assert all(r.get("vc_status") is None for r in rows)

    ue_control("cbfc", state="sender_disable", ultra_ethernet_names=["ue"])
    for port_name in ("tx", "rx"):
        assert ue_ixn(port_name).CbfcSender.Enable is False
        assert ue_ixn(port_name).CbfcReceiver.Enable is True
    ue_control("cbfc", state="disable_all")
    for port_name in ("tx", "rx"):
        assert ue_ixn(port_name).CbfcReceiver.Enable is False
    ue_control("cbfc", state="enable_all")
    for port_name in ("tx", "rx"):
        assert ue_ixn(port_name).CbfcSender.Enable is True
        assert ue_ixn(port_name).CbfcReceiver.Enable is True


def test_ue_cbfc_unconfigured_direction(api, ue_b2b_config, ue_control):
    """
    Enabling a CBFC direction that is not configured is a 400 error
    """
    config = ue_b2b_config
    ue = config.ultra_ethernet.add(name="ue", port_names=["tx", "rx"])
    _add_vcs(ue.cbfc.sender)
    api.set_config(config)
    with pytest.raises(Exception) as err:
        ue_control("cbfc", state="receiver_enable")
    assert err.value.args[0] == 400
    assert "cbfc receiver is not configured" in str(err.value)


def test_ue_cbfc_traffic_and_stats(
    api, ue_b2b_config, utils, ue_metrics, ue_llr_cbfc_rows
):
    """
    CBFC sender on tx and receiver on rx with matching per-VC lossless
    channels; the PCP 3 flow maps to lossless VC 0. Validates CC/CF exchange,
    credit state and lossless delivery.
    Needs the two ports to be connected back-to-back.
    """
    config = ue_b2b_config
    tx_ue = config.ultra_ethernet.add(name="ue_tx", port_names=["tx"])
    tx_ue.cbfc.sender.credit_limit.choice = "per_vc"
    tx_ue.cbfc.sender.cc_message.generation = "all"
    _add_vcs(tx_ue.cbfc.sender)
    rx_ue = config.ultra_ethernet.add(name="ue_rx", port_names=["rx"])
    rx_ue.cbfc.receiver.credit_limit.choice = "per_vc"
    _add_vcs(rx_ue.cbfc.receiver)
    api.set_config(config)

    utils.start_traffic(api, config)
    utils.wait_for(
        lambda: utils.is_traffic_stopped(api),
        "traffic stopped",
        timeout_seconds=120,
    )
    time.sleep(3)

    _, flow_results = utils.get_all_stats(api)
    flow_metric = flow_results[0]
    assert (
        flow_metric.frames_tx == config.flows[0].duration.fixed_packets.packets
    )
    assert flow_metric.frames_rx == flow_metric.frames_tx

    rows = ue_llr_cbfc_rows()
    tx_row, rx_row = rows["tx"], rows["rx"]
    assert tx_row.cbfc_tx_cc_update_type_1 > 0
    assert tx_row.cbfc_tx_cc_update_type_2 > 0
    assert tx_row.cbfc_rx_cf_update_ctl_os > 0
    assert rx_row.cbfc_rx_cc_update_type_1 > 0
    assert rx_row.cbfc_rx_cc_update_type_2 > 0
    assert rx_row.cbfc_tx_cf_update_ctl_os > 0

    sender_rows = ue_metrics("sender_vc_stat", port_names=["tx"])
    assert len(sender_rows) == len(VCS)
    for row in sender_rows:
        assert row.port_excess_credit_free_error is False
        assert row.excess_credit_free_error is False
        assert row.received_cf_update_count > 0

    receiver_rows = ue_metrics("receiver_vc_stat", port_names=["rx"])
    assert len(receiver_rows) == len(VCS)
    for row in receiver_rows:
        assert row.port_credit_limit_exceed_error is False
        assert row.credit_limit_exceed_error is False
        assert row.lost_credit_err is False

    # the PCP 3 flow is accounted on lossless VC 0 at both ends and every
    # consumed credit is freed once traffic has drained; CC counters are
    # 20-bit and CF counters 15-bit cyclic, so compare modulo 2^15
    flow = config.flows[0]
    credits = flow.duration.fixed_packets.packets * (
        flow.size.fixed // tx_ue.cbfc.sender.credit_size
    )
    sender_vc = [r for r in sender_rows if r.vc_id == 0][0]
    receiver_vc = [r for r in receiver_rows if r.vc_id == 0][0]
    assert sender_vc.s_vc_cc == credits % CC_MODULO
    assert receiver_vc.r_vc_cc == sender_vc.s_vc_cc
    assert sender_vc.s_vc_cf == sender_vc.s_vc_cc % CF_MODULO
    assert receiver_vc.r_vc_cf == receiver_vc.r_vc_cc % CF_MODULO


if __name__ == "__main__":
    pytest.main(["-s", __file__])
