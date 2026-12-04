import time

import pytest

# needs back-to-back Ultra Ethernet capable ports, which CI does not have
pytestmark = pytest.mark.skip(
    reason="Skipping this test in CI due to setup unavailability"
)

LLR_PORTS = ("tx", "rx")


def _configure_llr(config, **llr_fields):
    ue = config.ultra_ethernet.add(name="ue", port_names=list(LLR_PORTS))
    ue.llr.local_enable = True
    ue.llr.remote_enable = True
    for key, value in llr_fields.items():
        setattr(ue.llr, key, value)
    return ue


def test_ue_config_readback(api, ue_b2b_config, ue_ixn):
    """
    Push non-default PHY, LLR, impairment and flow settings and validate
    them on /vport/ultraEthernet and /configElement/ue.
    Does not need traffic to pass between the ports.
    """
    config = ue_b2b_config
    ue = _configure_llr(
        config,
        outstanding_seq_max=1024,
        outstanding_data_max=131072,
        replay_timer_max=60000,
        replay_count_max=3,
        pcs_lost_status_timer_max=1000000,
        data_age_timer_max=10000000,
        init_behavior="block",
        flush_behavior="best_effort",
        re_init_on_discard=True,
    )
    ue.phy.o_code = 10
    tx_os = ue.phy.tx_control_ordered_set
    # IxNetwork rounds CtlOS spacing up to an 8-byte boundary
    tx_os.min_spacing = 800
    tx_os.min_spacing_at_frame_start = 128
    tx_os.min_spacing_within_frame = 4096
    tx_os.llr_target_spacing = 1024
    tx_os.cbfc_cf_min_timer = 1000
    tx_os.cbfc_cf_max_timer = 70000
    # set -> check enabled, 0 is a legal value; unset -> check disabled
    ue.phy.rx_control_ordered_set.min_spacing = 0
    ue.phy.rx_control_ordered_set.llr_ack_nack_min_spacing = 800
    imp = ue.impairment
    imp.llr_frame_sequence_jump.skip_count = 10
    imp.llr_frame_sequence_jump.delta_error = 2
    imp.llr_generate_nack.skip_count = 5
    imp.llr_generate_nack.simulated_frame_loss_count = 3
    imp.llr_ack_nack_incorrect_sequence_number.ctl_os_type = "nack"
    imp.llr_ack_nack_incorrect_sequence_number.delta_sequence_number = -2
    imp.tx_ctl_os_drop.ack = True
    imp.tx_ctl_os_drop.cf = True
    imp.tx_ctl_os_delay.delay = 500
    config.flows[0].ultra_ethernet.llr_eligible = True

    api.set_config(config)

    for port_name in LLR_PORTS:
        ixn_ue = ue_ixn(port_name)
        phy = ixn_ue.Phy
        assert phy.OCode == "0xA"
        assert phy.TxCtlOSMinSpacing == 800
        assert phy.TxCtlOSMinSpacingStartPkt == 128
        assert phy.TxCtlOSMinSpacingWithinPkt == 4096
        assert phy.LlrCtlOSTargetSpacing == 1024
        assert phy.CfMinTimerBytes == 1000
        assert phy.CfMaxTimerBytes == 70000
        assert phy.RxValEnableCtlosMinSpacing is True
        assert phy.RxValCtlosMinSpacing == 0
        assert phy.RxValEnableLlrAckNack is True
        assert phy.RxValLlrAckNackSpacing == 800
        assert phy.RxValEnableLlrMinInit is False
        assert phy.RxValEnableCfUpdate is False

        llr = ixn_ue.LinkLayerRetry
        assert llr.LocalEnable is True
        assert llr.RemoteEnable is True
        assert llr.OutstandingSeqMax == 1024
        assert llr.OutstandingDataMax == 131072
        assert llr.ReplayTimerMax == 60000
        assert llr.ReplayCtMax == 3
        assert int(llr.PcsLostStatusTimerMax) == 1000000
        assert int(llr.DataAgeTimerMax) == 10000000
        assert llr.LlrInitBehavior == "block"
        assert llr.LlrFlushBehavior == "bestEffort"
        assert llr.ReInitOnDiscard is True

        ixn_imp = ixn_ue.Impairment
        assert ixn_imp.LlrFrameSeqJump.SkipCount == 10
        assert ixn_imp.LlrFrameSeqJump.DeltaError == 2
        assert ixn_imp.LlrRxFrameDrop.SkipCount == 5
        assert ixn_imp.LlrRxFrameDrop.SimulatedFrameLossCount == 3
        assert ixn_imp.LlrAckNackSequence.CtlOSType == "nack"
        assert ixn_imp.LlrAckNackSequence.DeltaSequenceNumber == -2
        assert ixn_imp.TxCtlOSDrop.EnableDropAck is True
        assert ixn_imp.TxCtlOSDrop.EnableDropCF is True
        assert ixn_imp.TxCtlOSDrop.EnableDropNack is False
        assert ixn_imp.TxCtlOSDelay.DelayNs == 500
        # configuring an impairment must never start it
        assert ixn_imp.TxCtlOSDrop.TestState == "notRunning"

        # no cbfc block -> CBFC disabled
        assert ixn_ue.CbfcSender.Enable is False
        assert ixn_ue.CbfcReceiver.Enable is False

    ce = api._traffic_item.find(Name="^ue_flow$").ConfigElement.find()
    assert ce.Ue.LlrEligible is True


def test_ue_llr_control(api, ue_b2b_config, ue_ixn, ue_control):
    """
    Each LLR control state toggles LocalEnable/RemoteEnable on every port of
    the targeted ultra_ethernet instances (empty names -> all instances).
    """
    config = ue_b2b_config
    _configure_llr(config)
    api.set_config(config)

    expected = {
        "disable_all": (False, False),
        "local_enable": (True, False),
        "remote_enable": (True, True),
        "local_disable": (False, True),
        "remote_disable": (False, False),
        "enable_all": (True, True),
    }
    for state, (local, remote) in expected.items():
        ue_control("llr", state=state, ultra_ethernet_names=["ue"])
        for port_name in LLR_PORTS:
            llr = ue_ixn(port_name).LinkLayerRetry
            assert (llr.LocalEnable, llr.RemoteEnable) == (
                local,
                remote,
            ), state

    ue_control("llr", state="disable_all")
    for port_name in LLR_PORTS:
        llr = ue_ixn(port_name).LinkLayerRetry
        assert (llr.LocalEnable, llr.RemoteEnable) == (False, False)

    with pytest.raises(Exception) as err:
        ue_control("llr", state="enable_all", ultra_ethernet_names=["missing"])
    assert err.value.args[0] == 400


def test_ue_impairment_control(api, ue_b2b_config, ue_control, ue_metrics):
    """
    Impairments are configured by set_config and run by set_control_state.
    impairment_stat reports only configured impairments; starting an
    unconfigured impairment is a 400 error.
    """
    config = ue_b2b_config
    ue = _configure_llr(config)
    ue.impairment.tx_ctl_os_drop.ack = True
    ue.impairment.llr_frame_crc_error.skip_count = 100
    api.set_config(config)

    def states():
        return {
            (row.port_name, row.impairment): row.state
            for row in ue_metrics("impairment_stat")
        }

    configured = {
        (p, i)
        for p in LLR_PORTS
        for i in ("tx_ctl_os_drop", "llr_frame_crc_error")
    }
    assert set(states().keys()) == configured
    assert set(states().values()) == {"not_running"}

    ue_control(
        "impairment",
        port_names=["tx"],
        impairment="tx_ctl_os_drop",
        state="start",
    )
    current = states()
    assert current[("tx", "tx_ctl_os_drop")] == "running"
    assert current[("rx", "tx_ctl_os_drop")] == "not_running"

    ue_control(
        "impairment",
        port_names=["tx"],
        impairment="tx_ctl_os_drop",
        state="stop",
    )
    assert states()[("tx", "tx_ctl_os_drop")] in ("stopping", "not_running")

    ue_control("impairment", impairment="tx_ctl_os_drop", state="start_all")
    current = states()
    assert current[("tx", "tx_ctl_os_drop")] == "running"
    assert current[("rx", "tx_ctl_os_drop")] == "running"
    ue_control("impairment", impairment="tx_ctl_os_drop", state="stop_all")
    time.sleep(2)
    assert set(states().values()) == {"not_running"}

    with pytest.raises(Exception) as err:
        ue_control(
            "impairment",
            port_names=["tx"],
            impairment="llr_tx_force_replay",
            state="start",
        )
    assert err.value.args[0] == 400
    assert "llr_tx_force_replay is not configured on port tx" in str(err.value)


def test_ue_llr_traffic_and_stats(api, ue_b2b_config, utils, ue_llr_cbfc_rows):
    """
    LLR enabled on both ports with an LLR-eligible flow. Validates the
    healthy-link expectations used by the UEC regression suite.
    Needs the two ports to be connected back-to-back.
    """
    config = ue_b2b_config
    _configure_llr(config)
    flow = config.flows[0]
    flow.ultra_ethernet.llr_eligible = True
    api.set_config(config)

    def llr_modes_on():
        rows = ue_llr_cbfc_rows(["llr_mode_local", "llr_mode_remote"])
        return all(
            rows[p].llr_mode_local == "on" and rows[p].llr_mode_remote == "on"
            for p in LLR_PORTS
        )

    utils.wait_for(llr_modes_on, "LLR mode on", timeout_seconds=30)

    utils.start_traffic(api, config)
    utils.wait_for(
        lambda: utils.is_traffic_stopped(api),
        "traffic stopped",
        timeout_seconds=120,
    )
    time.sleep(3)

    _, flow_results = utils.get_all_stats(api)
    flow_metric = flow_results[0]
    assert flow_metric.frames_tx == flow.duration.fixed_packets.packets
    assert flow_metric.frames_rx == flow_metric.frames_tx

    rows = ue_llr_cbfc_rows()
    for port_name in LLR_PORTS:
        row = rows[port_name]
        assert row.llr_mode_local == "on"
        assert row.llr_mode_remote == "on"
        assert row.llr_transmit_state == "advance"
        assert row.llr_ack_nack_transmit_state == "send_acks"
        assert row.round_trip_time_valid is True
        assert row.round_trip_time_ns > 0
        assert row.tx_ack_ctl_os > 0
        assert row.rx_ack_ctl_os > 0
        for error_counter in (
            "tx_nack_ctl_os",
            "rx_nack_ctl_os",
            "rx_ack_nack_seq_error",
            "rx_poisoned",
            "rx_bad",
            "rx_missing_seq",
            "rx_duplicate_seq",
            "rx_replay",
            "tx_replay_event",
        ):
            assert getattr(row, error_counter) == 0, error_counter

    tx_row, rx_row = rows["tx"], rows["rx"]
    assert tx_row.tx_ok >= flow_metric.frames_tx
    assert tx_row.tx_ok - tx_row.replayed_packet == rx_row.rx_expected_seq_good
    assert tx_row.tx_seq == rx_row.rx_next_seq

    filtered = ue_llr_cbfc_rows(["tx_ok"])["tx"]
    assert filtered.port_name == "tx"
    assert filtered.tx_ok == tx_row.tx_ok
    assert filtered.get("rx_ok") is None


if __name__ == "__main__":
    pytest.main(["-s", __file__])
