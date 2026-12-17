"""LLR scenarios reproduced from the UEC LLR regression suite
(UltraEthernet/LLR/b2b/26.5) through the snappi Ultra Ethernet model.

Each test needs the two ports cabled back-to-back. LLR counters are
cumulative, so checks compare snapshots taken around each phase.
Port "tx" sends the data stream; port "rx" receives it and returns ACK/NACK.
"""

import time

import pytest

# needs back-to-back Ultra Ethernet capable ports, which CI does not have
pytestmark = pytest.mark.skip(
    reason="Skipping this test in CI due to setup unavailability"
)

PORTS = ["tx", "rx"]
NO_ERRORS = ("rx_bad", "rx_poisoned")
SEQ_SPACE = 2**20
# traffic start clears the port and UE counters, so after a run the counters
# cover that run only and the baseline is zero
ZERO = {"tx": {}, "rx": {}}


def configure_llr(config, **fields):
    """LLR on both ports with the regression suite's common settings"""
    ue = config.ultra_ethernet.add(name="ue", port_names=PORTS)
    llr = ue.llr
    llr.local_enable = True
    llr.remote_enable = True
    llr.replay_timer_max = 65535
    llr.replay_count_max = 3
    llr.data_age_timer_max = 60000000
    llr.outstanding_data_max = 131072
    llr.outstanding_seq_max = 1024
    llr.pcs_lost_status_timer_max = 1000000
    llr.init_behavior = "block"
    llr.flush_behavior = "best_effort"
    for key, value in fields.items():
        setattr(llr, key, value)
    return ue


def wait_for_advance(ue_llr_cbfc_rows, utils, timeout=30):
    def advance():
        rows = ue_llr_cbfc_rows(["llr_transmit_state"])
        return all(
            rows[p].get("llr_transmit_state") == "advance" for p in PORTS
        )

    utils.wait_for(advance, "LLR ADVANCE", timeout_seconds=timeout)


def impairment(ue_control, name, port, state):
    ue_control("impairment", port_names=[port], impairment=name, state=state)


def assert_flush_until_reinit(after, ue_control, ue_llr_cbfc_rows, utils):
    """once replay_count_max is reached tx stays in FLUSH, even after ACKs
    flow again, until LLR is re-initialised (frames keep flowing best effort)
    """
    assert after["tx"]["llr_transmit_state"] == "flush"
    ue_control("llr", state="disable_all")
    ue_control("llr", state="enable_all")
    wait_for_advance(ue_llr_cbfc_rows, utils)


def assert_no_errors(after, before, ue_delta):
    for port in PORTS:
        for counter in NO_ERRORS:
            assert ue_delta(after, before, port, counter) == 0, (port, counter)


def run_with_impairment(
    ue_traffic,
    ue_control,
    ue_counters,
    name,
    port,
    baseline_s=3,
    impair_s=5,
    recover_s=5,
    restart=False,
):
    """continuous traffic: baseline, impairment window, recovery.
    `restart` re-fires one-shot impairments during the window.
    Returns (before, during, after) counter snapshots.
    """
    ue_traffic.start()
    time.sleep(baseline_s)
    before = ue_counters()
    impairment(ue_control, name, port, "start")
    end = time.time() + impair_s
    while time.time() < end:
        time.sleep(1)
        if restart:
            impairment(ue_control, name, port, "stop")
            impairment(ue_control, name, port, "start")
    during = ue_counters()
    impairment(ue_control, name, port, "stop")
    time.sleep(recover_s)
    ue_traffic.stop()
    after = ue_counters()
    return before, during, after


def test_llr_bidirectional(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_counters,
    ue_delta,
    ue_llr_cbfc_rows,
    utils,
):
    """[llr_bidirectional_test] LLR runs independently in each direction"""
    config = ue_ports_config
    configure_llr(config)
    ue_flow(config, "fwd", "tx", "rx", rate=50, seconds=10, llr_eligible=True)
    ue_flow(config, "rev", "rx", "tx", rate=50, seconds=10, llr_eligible=True)
    api.set_config(config)
    wait_for_advance(ue_llr_cbfc_rows, utils)

    before = ZERO
    ue_traffic.run()
    after = ue_counters()

    ue_traffic.assert_no_loss()
    for port in PORTS:
        assert ue_delta(after, before, port, "tx_ok") > 0
        assert ue_delta(after, before, port, "rx_ok") > 0
        for counter in NO_ERRORS + (
            "rx_missing_seq",
            "rx_duplicate_seq",
            "rx_ack_nack_seq_error",
        ):
            assert ue_delta(after, before, port, counter) == 0, counter
        assert after[port]["llr_transmit_state"] == "advance"


@pytest.mark.parametrize("delta_error", [10, 20])
def test_llr_frame_sequence_jump(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_control,
    ue_counters,
    ue_delta,
    ue_llr_cbfc_rows,
    utils,
    delta_error,
):
    """[llr_seq_jump_test, llr_burst_drop_recovery_test, UeLlrIpv6SeqJumpTest]
    a sequence gap on tx is NACKed by rx and replayed by tx without loss
    """
    config = ue_ports_config
    ue = configure_llr(config)
    ue.impairment.llr_frame_sequence_jump.skip_count = 100
    ue.impairment.llr_frame_sequence_jump.delta_error = delta_error
    ue_flow(config, "f", rate=10, llr_eligible=True)
    api.set_config(config)
    wait_for_advance(ue_llr_cbfc_rows, utils)

    before, _, after = run_with_impairment(
        ue_traffic, ue_control, ue_counters, "llr_frame_sequence_jump", "tx"
    )

    # the hardware caps the effective jump (DeltaError 20 reports a gap of 10)
    assert ue_delta(after, before, "rx", "rx_missing_seq") > 0
    assert ue_delta(after, before, "rx", "tx_nack_ctl_os") > 0
    assert ue_delta(after, before, "tx", "rx_nack_ctl_os") > 0
    assert ue_delta(after, before, "tx", "tx_replay_event") > 0
    assert ue_delta(after, before, "tx", "replayed_packet") > 0
    assert ue_delta(after, before, "tx", "tx_discard") == 0
    assert_no_errors(after, before, ue_delta)
    ue_traffic.assert_no_loss()
    assert after["tx"]["llr_transmit_state"] == "advance"


def test_llr_frame_crc_error(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_control,
    ue_counters,
    ue_delta,
    ue_llr_cbfc_rows,
    utils,
):
    """[llr_crc_test, UeLlrCrc, llr_jumbo_replay_buffer_test] a frame sent
    with a bad CRC is rejected by rx and recovered by NACK + replay; the
    bad frame is received (no gap) and go-back-N leaves no duplicates
    """
    config = ue_ports_config
    ue = configure_llr(config)
    ue.impairment.llr_frame_crc_error.skip_count = 999
    ue_flow(config, "f", size=9000, rate=5, llr_eligible=True)
    api.set_config(config)
    wait_for_advance(ue_llr_cbfc_rows, utils)

    before, _, after = run_with_impairment(
        ue_traffic,
        ue_control,
        ue_counters,
        "llr_frame_crc_error",
        "tx",
        restart=True,
    )

    bad = ue_delta(after, before, "rx", "rx_bad")
    assert bad >= 1
    assert ue_delta(after, before, "rx", "rx_expected_seq_bad") == bad
    assert ue_delta(after, before, "tx", "tx_replay_event") >= 1
    assert ue_delta(after, before, "tx", "replayed_packet") >= 1
    assert ue_delta(after, before, "rx", "rx_missing_seq") == 0
    assert ue_delta(after, before, "rx", "rx_duplicate_seq") == 0
    assert ue_delta(after, before, "rx", "rx_poisoned") == 0
    assert ue_delta(after, before, "tx", "tx_discard") == 0
    ue_traffic.assert_no_loss()
    assert after["tx"]["llr_transmit_state"] == "advance"


def test_llr_poisoned_crc_error(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_control,
    ue_counters,
    ue_delta,
    ue_llr_cbfc_rows,
    utils,
):
    """[llr_poisoned_crc_test, UeLlrIpv6FrameImpairmentPoisonedCrc,
    UeLlr_ipv4_trafficPoisonedCrc] a poisoned frame is counted as poisoned
    at both ends, is not NACKed or replayed and keeps the link in ADVANCE
    """
    config = ue_ports_config
    ue = configure_llr(config)
    ue.impairment.llr_poisoned_crc_error.skip_count = 50
    ue_flow(config, "f", rate=10, llr_eligible=True)
    api.set_config(config)
    wait_for_advance(ue_llr_cbfc_rows, utils)

    before, _, after = run_with_impairment(
        ue_traffic, ue_control, ue_counters, "llr_poisoned_crc_error", "tx"
    )

    poisoned = ue_delta(after, before, "tx", "tx_poisoned")
    assert poisoned >= 1
    assert ue_delta(after, before, "rx", "rx_poisoned") == poisoned
    assert (
        ue_delta(after, before, "rx", "rx_expected_seq_poisoned") == poisoned
    )
    assert ue_delta(after, before, "tx", "tx_replay_event") == 0
    assert ue_delta(after, before, "rx", "tx_nack_ctl_os") == 0
    assert ue_delta(after, before, "rx", "rx_bad") == 0
    assert ue_delta(after, before, "rx", "rx_missing_seq") == 0
    assert ue_delta(after, before, "rx", "rx_duplicate_seq") == 0
    flow = ue_traffic.flows()["f"]
    # a poisoned frame carries a bad FCS on the wire and is not replayed
    assert flow.frames_tx - flow.frames_rx == poisoned
    assert after["tx"]["llr_transmit_state"] == "advance"


def test_llr_generate_nack(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_control,
    ue_counters,
    ue_delta,
    ue_llr_cbfc_rows,
    utils,
):
    """[UeLlr_ipv6_traffic_RxFrameDrop, llr_impairment_test] rx simulates the
    loss of a received frame and NACKs it; tx replays without loss
    """
    config = ue_ports_config
    ue = configure_llr(config)
    ue.impairment.llr_generate_nack.skip_count = 50
    ue.impairment.llr_generate_nack.simulated_frame_loss_count = 5
    ue_flow(config, "f", rate=10, llr_eligible=True)
    api.set_config(config)
    wait_for_advance(ue_llr_cbfc_rows, utils)

    before, _, after = run_with_impairment(
        ue_traffic, ue_control, ue_counters, "llr_generate_nack", "rx"
    )

    assert ue_delta(after, before, "rx", "tx_nack_ctl_os") > 0
    assert ue_delta(after, before, "tx", "rx_nack_ctl_os") > 0
    assert ue_delta(after, before, "tx", "tx_replay_event") > 0
    assert ue_delta(after, before, "tx", "replayed_packet") > 0
    assert_no_errors(after, before, ue_delta)
    # the "lost" frames were in fact delivered, so their replays reach the
    # MAC a second time
    ue_traffic.assert_no_loss(allow_duplicates=True)
    assert after["tx"]["llr_transmit_state"] == "advance"


def test_llr_ack_nack_incorrect_sequence_number(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_control,
    ue_counters,
    ue_delta,
    ue_llr_cbfc_rows,
    utils,
):
    """[llr_ack_seq_error_test, llr_ack_nack_seq_error_test,
    UeLlrIpv4AckIncorrectSeq] an ACK with a wrong sequence number is detected
    and ignored: no discard, no gap, no loss
    """
    config = ue_ports_config
    ue = configure_llr(config)
    imp = ue.impairment.llr_ack_nack_incorrect_sequence_number
    imp.ctl_os_type = "ack"
    imp.skip_count = 0
    imp.delta_sequence_number = 1000
    ue_flow(config, "f", rate=10, llr_eligible=True)
    api.set_config(config)
    wait_for_advance(ue_llr_cbfc_rows, utils)

    before, during, after = run_with_impairment(
        ue_traffic,
        ue_control,
        ue_counters,
        "llr_ack_nack_incorrect_sequence_number",
        "rx",
    )

    assert ue_delta(during, before, "tx", "rx_ack_nack_seq_error") > 0
    assert ue_delta(after, before, "tx", "tx_discard") == 0
    assert ue_delta(after, before, "rx", "rx_missing_seq") == 0
    assert_no_errors(after, before, ue_delta)
    ue_traffic.assert_no_loss()
    assert during["tx"]["llr_transmit_state"] == "advance"
    assert after["tx"]["llr_transmit_state"] == "advance"


def test_llr_ack_sequence_freeze(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_control,
    ue_counters,
    ue_delta,
    ue_llr_cbfc_rows,
    utils,
):
    """[UeLlrIpv6AckSeqFreezeTest] with the ACK sequence frozen, tx replays
    replay_count_max times and stays in FLUSH while rx discards the replays
    as duplicates; re-initialising LLR restores ADVANCE"""
    config = ue_ports_config
    ue = configure_llr(config)
    ue.impairment.llr_ack_sequence_freeze.skip_count = 50
    ue_flow(config, "f", rate=10, llr_eligible=True)
    api.set_config(config)
    wait_for_advance(ue_llr_cbfc_rows, utils)

    before, during, after = run_with_impairment(
        ue_traffic, ue_control, ue_counters, "llr_ack_sequence_freeze", "rx"
    )

    assert during["tx"]["llr_transmit_state"] == "flush"
    assert after["rx"]["llr_transmit_state"] == "advance"
    assert after["tx"]["llr_ack_nack_transmit_state"] == "send_acks"
    assert ue_delta(after, before, "tx", "tx_replay_event") >= 3
    assert ue_delta(after, before, "tx", "flush_replay_count_max_reached") > 0
    assert ue_delta(after, before, "tx", "replayed_packet") > 0
    assert ue_delta(after, before, "rx", "rx_duplicate_seq") > 0
    assert_no_errors(after, before, ue_delta)
    assert_flush_until_reinit(after, ue_control, ue_llr_cbfc_rows, utils)


def test_llr_tx_force_replay(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_control,
    ue_counters,
    ue_delta,
    ue_llr_cbfc_rows,
    utils,
):
    """[llr_tx_force_replay_test] a forced replay resends outstanding frames,
    which rx discards as duplicates"""
    config = ue_ports_config
    ue = configure_llr(config)
    ue.impairment.llr_tx_force_replay.skip_count = 0
    ue_flow(config, "f", rate=50, llr_eligible=True)
    api.set_config(config)
    wait_for_advance(ue_llr_cbfc_rows, utils)

    before, _, after = run_with_impairment(
        ue_traffic,
        ue_control,
        ue_counters,
        "llr_tx_force_replay",
        "tx",
        restart=True,
    )

    assert ue_delta(after, before, "tx", "tx_replay_event") > 0
    assert ue_delta(after, before, "tx", "replayed_packet") > 0
    assert ue_delta(after, before, "rx", "rx_duplicate_seq") > 0
    assert ue_delta(after, before, "rx", "rx_missing_seq") == 0
    assert_no_errors(after, before, ue_delta)
    ue_traffic.assert_no_loss()
    assert after["tx"]["llr_transmit_state"] == "advance"


def test_llr_init_echo_incorrect_content(
    api,
    ue_ports_config,
    ue_flow,
    ue_control,
    ue_counters,
    ue_delta,
    ue_llr_cbfc_rows,
    utils,
):
    """[UeLlrIpv6InitEchoError, llr_init_echo_seq_error_test] while rx echoes
    a wrong INIT_ECHO, tx cannot leave INIT; it reaches ADVANCE once the
    impairment stops"""
    config = ue_ports_config
    ue = configure_llr(config)
    ue.impairment.llr_init_echo_incorrect_content.incorrect_sequence_number = (
        True
    )
    ue.impairment.llr_init_echo_incorrect_content.incorrect_data_value = True
    api.set_config(config)
    wait_for_advance(ue_llr_cbfc_rows, utils)

    impairment(ue_control, "llr_init_echo_incorrect_content", "rx", "start")
    # re-run the INIT handshake
    ue_control("llr", state="disable_all")
    ue_control("llr", state="enable_all")
    before = ue_counters()
    time.sleep(5)
    during = ue_counters()
    assert during["tx"]["llr_transmit_state"] == "init"
    assert ue_delta(during, before, "tx", "tx_init_ctl_os") > 0
    assert ue_delta(during, before, "tx", "init_complete") == 0
    assert during["tx"].get("round_trip_time_valid") is not True

    impairment(ue_control, "llr_init_echo_incorrect_content", "rx", "stop")
    wait_for_advance(ue_llr_cbfc_rows, utils)
    after = ue_counters()
    assert ue_delta(after, during, "tx", "init_complete") > 0
    assert after["tx"]["round_trip_time_valid"] is True
    assert_no_errors(after, before, ue_delta)


def test_llr_tx_ctl_os_drop(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_control,
    ue_counters,
    ue_delta,
    ue_llr_cbfc_rows,
    utils,
):
    """[llr_tx_ctlos_drop_test] rx drops the ACKs it transmits; tx replays on
    its replay timer (no NACK) and recovers without loss"""
    config = ue_ports_config
    ue = configure_llr(config)
    ue.impairment.tx_ctl_os_drop.ack = True
    ue_flow(config, "f", rate=50, llr_eligible=True)
    api.set_config(config)
    wait_for_advance(ue_llr_cbfc_rows, utils)

    before, _, after = run_with_impairment(
        ue_traffic, ue_control, ue_counters, "tx_ctl_os_drop", "rx"
    )

    assert ue_delta(after, before, "rx", "tx_ack_ctl_os_dropped") > 0
    assert ue_delta(after, before, "tx", "tx_replay_event") > 0
    assert ue_delta(after, before, "tx", "replay_timer_expired") > 0
    assert ue_delta(after, before, "tx", "flush_replay_count_max_reached") > 0
    assert ue_delta(after, before, "rx", "tx_nack_ctl_os") == 0
    assert ue_delta(after, before, "tx", "rx_nack_ctl_os") == 0
    assert_no_errors(after, before, ue_delta)
    ue_traffic.assert_no_loss()
    assert_flush_until_reinit(after, ue_control, ue_llr_cbfc_rows, utils)


def test_llr_replay_timer(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_control,
    ue_counters,
    ue_delta,
    ue_llr_cbfc_rows,
    utils,
):
    """[llr_replay_timer_test, llr_100pct_no_loss_replay_test] tx drops the
    ACKs it receives, so replays are timer driven (no NACK); rx discards the
    replayed frames as duplicates"""
    config = ue_ports_config
    ue = configure_llr(config)
    ue.impairment.rx_ctl_os_drop.ack = True
    ue_flow(config, "f", rate=10, llr_eligible=True)
    api.set_config(config)
    wait_for_advance(ue_llr_cbfc_rows, utils)

    before, _, after = run_with_impairment(
        ue_traffic, ue_control, ue_counters, "rx_ctl_os_drop", "tx"
    )

    assert ue_delta(after, before, "tx", "rx_ack_ctl_os_dropped") > 0
    assert ue_delta(after, before, "tx", "replay_timer_expired") > 0
    assert ue_delta(after, before, "tx", "tx_replay_event") > 0
    assert ue_delta(after, before, "rx", "rx_duplicate_seq") > 0
    assert ue_delta(after, before, "tx", "rx_nack_ctl_os") == 0
    assert ue_delta(after, before, "rx", "tx_nack_ctl_os") == 0
    assert_no_errors(after, before, ue_delta)
    ue_traffic.assert_no_loss()
    assert_flush_until_reinit(after, ue_control, ue_llr_cbfc_rows, utils)


def test_llr_tx_ctl_os_delay(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_control,
    ue_counters,
    ue_delta,
    ue_llr_cbfc_rows,
    utils,
):
    """[llr_ctlos_delay_timer_test] ACKs delayed by 5 us stay well inside a
    20 us replay timer: no spurious replay, discard or loss"""
    config = ue_ports_config
    ue = configure_llr(config, replay_timer_max=20000)
    ue.impairment.tx_ctl_os_delay.delay = 5000
    ue_flow(config, "f", rate=10, llr_eligible=True)
    api.set_config(config)
    wait_for_advance(ue_llr_cbfc_rows, utils)

    before, _, after = run_with_impairment(
        ue_traffic,
        ue_control,
        ue_counters,
        "tx_ctl_os_delay",
        "rx",
        impair_s=10,
    )

    assert ue_delta(after, before, "tx", "tx_ok") > 0
    assert ue_delta(after, before, "tx", "tx_replay_event") == 0
    assert ue_delta(after, before, "tx", "tx_discard") == 0
    assert_no_errors(after, before, ue_delta)
    ue_traffic.assert_no_loss()
    assert after["tx"]["llr_transmit_state"] == "advance"


def test_llr_rx_ctl_os_drop_types(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_control,
    ue_counters,
    ue_delta,
    ue_llr_cbfc_rows,
    utils,
):
    """[llr_ctlos_drop_types_test] dropped INIT (at rx) or INIT_ECHO (at tx)
    keeps LLR in INIT until the drop stops; dropped NACKs are counted and
    recovery falls back to the replay timer"""
    config = ue_ports_config
    tx_ue = configure_llr(config)
    tx_ue.port_names = ["tx"]
    rx_ue = config.ultra_ethernet.add(name="ue_rx", port_names=["rx"])
    rx_ue.llr.deserialize(tx_ue.llr.serialize())
    rx_ue.impairment.rx_ctl_os_drop.init = True
    tx_ue.impairment.rx_ctl_os_drop.init_echo = True
    tx_ue.impairment.rx_ctl_os_drop.nack = True
    tx_ue.impairment.llr_frame_sequence_jump.skip_count = 0
    tx_ue.impairment.llr_frame_sequence_jump.delta_error = 5
    ue_flow(config, "f", rate=10, llr_eligible=True)
    api.set_config(config)
    wait_for_advance(ue_llr_cbfc_rows, utils)

    def reinit_with_drop(port, counter):
        before = ue_counters()
        impairment(ue_control, "rx_ctl_os_drop", port, "start")
        # the drop must be armed in hardware before the INIT handshake re-runs
        time.sleep(2)
        ue_control("llr", state="disable_all")
        ue_control("llr", state="enable_all")
        time.sleep(5)
        during = ue_counters()
        assert ue_delta(during, before, port, counter) > 0, counter
        assert during["tx"]["llr_transmit_state"] == "init"
        impairment(ue_control, "rx_ctl_os_drop", port, "stop")
        wait_for_advance(ue_llr_cbfc_rows, utils)

    reinit_with_drop("rx", "rx_init_ctl_os_dropped")
    reinit_with_drop("tx", "rx_init_echo_ctl_os_dropped")

    # NACKs for a sequence gap dropped at tx
    ue_traffic.start()
    time.sleep(2)
    before = ue_counters()
    impairment(ue_control, "rx_ctl_os_drop", "tx", "start")
    impairment(ue_control, "llr_frame_sequence_jump", "tx", "start")
    time.sleep(5)
    impairment(ue_control, "llr_frame_sequence_jump", "tx", "stop")
    impairment(ue_control, "rx_ctl_os_drop", "tx", "stop")
    time.sleep(5)
    ue_traffic.stop()
    after = ue_counters()
    assert ue_delta(after, before, "rx", "tx_nack_ctl_os") > 0
    assert ue_delta(after, before, "tx", "rx_nack_ctl_os_dropped") > 0
    assert ue_delta(after, before, "tx", "tx_replay_event") > 0
    assert ue_delta(after, before, "tx", "replay_timer_expired") > 0
    ue_traffic.assert_no_loss()


FLUSH_CASES = {
    # [llr_replay_flush_test] replay_count_max reached -> FLUSH, discard
    "flush_discard": dict(flush_behavior="discard", re_init_on_discard=False),
    # [llr_flush_block_test] FLUSH holds the frames instead of discarding
    "flush_block": dict(flush_behavior="block", re_init_on_discard=False),
    # [llr_reinit_on_discard_test] discard re-runs the INIT handshake
    "reinit_on_discard": dict(
        flush_behavior="discard", re_init_on_discard=True
    ),
}


@pytest.mark.parametrize("case", FLUSH_CASES)
def test_llr_replay_count_flush(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_control,
    ue_counters,
    ue_delta,
    ue_llr_cbfc_rows,
    utils,
    case,
):
    """with ACKs dropped, tx replays replay_count_max times per cycle and then
    enters FLUSH with the configured behaviour; ADVANCE resumes afterwards"""
    config = ue_ports_config
    ue = configure_llr(
        config,
        replay_timer_max=20000,
        replay_count_max=3,
        outstanding_seq_max=4095,
        outstanding_data_max=6000000,
        **FLUSH_CASES[case],
    )
    ue.impairment.rx_ctl_os_drop.ack = True
    ue_flow(config, "f", rate=1, llr_eligible=True)
    api.set_config(config)
    wait_for_advance(ue_llr_cbfc_rows, utils)

    before, _, after = run_with_impairment(
        ue_traffic,
        ue_control,
        ue_counters,
        "rx_ctl_os_drop",
        "tx",
        impair_s=10,
    )

    flushes = ue_delta(after, before, "tx", "flush_replay_count_max_reached")
    assert flushes > 0
    assert ue_delta(after, before, "tx", "tx_replay_event") >= 3 * flushes
    assert ue_delta(after, before, "tx", "replayed_packet") > 0
    assert ue_delta(after, before, "rx", "rx_missing_seq") == 0
    if case == "flush_block":
        assert ue_delta(after, before, "tx", "tx_discard") == 0
    else:
        assert ue_delta(after, before, "tx", "tx_discard") > 0
    if case == "reinit_on_discard":
        assert ue_delta(after, before, "tx", "re_init_from_flush") > 0
        assert ue_delta(after, before, "tx", "init_complete") > 0
        assert after["tx"]["llr_transmit_state"] == "advance"
    else:
        assert ue_delta(after, before, "tx", "re_init_from_flush") == 0
    assert_no_errors(after, before, ue_delta)
    if case != "reinit_on_discard":
        assert_flush_until_reinit(after, ue_control, ue_llr_cbfc_rows, utils)


def test_llr_data_age_timer(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_control,
    ue_counters,
    ue_delta,
    ue_llr_cbfc_rows,
    utils,
):
    """[llr_data_age_timer_test] with an unlimited replay count, the data age
    timer is what forces FLUSH"""
    config = ue_ports_config
    ue = configure_llr(
        config,
        replay_timer_max=20000,
        replay_count_max=255,
        data_age_timer_max=2000000,
        outstanding_seq_max=4095,
        outstanding_data_max=6000000,
        flush_behavior="discard",
        re_init_on_discard=True,
    )
    ue.impairment.rx_ctl_os_drop.ack = True
    ue_flow(config, "f", rate=1, llr_eligible=True)
    api.set_config(config)
    wait_for_advance(ue_llr_cbfc_rows, utils)

    before, _, after = run_with_impairment(
        ue_traffic,
        ue_control,
        ue_counters,
        "rx_ctl_os_drop",
        "tx",
        impair_s=10,
    )

    assert ue_delta(after, before, "tx", "flush_data_age_timer_expired") > 0
    assert ue_delta(after, before, "tx", "flush_replay_count_max_reached") == 0
    assert ue_delta(after, before, "tx", "tx_replay_event") > 0
    assert ue_delta(after, before, "rx", "rx_missing_seq") == 0
    assert_no_errors(after, before, ue_delta)
    assert after["tx"]["llr_transmit_state"] == "advance"


BACKPRESSURE_CASES = {
    # [llr_backpressure_test, llr_max_outstanding_seq_test]
    "outstanding_seq": dict(
        outstanding_seq_max=512, outstanding_data_max=2331648
    ),
    # [llr_data_backpressure_test]
    "outstanding_data": dict(
        outstanding_seq_max=4095, outstanding_data_max=65536
    ),
}


@pytest.mark.parametrize("case", BACKPRESSURE_CASES)
def test_llr_outstanding_backpressure(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_control,
    ue_counters,
    ue_delta,
    ue_llr_cbfc_rows,
    utils,
    case,
):
    """while ACKs are dropped tx stops at the outstanding sequence / data
    limit and replays the window; no sequence gap, no NACK, no loss"""
    config = ue_ports_config
    ue = configure_llr(config, **BACKPRESSURE_CASES[case])
    ue.impairment.rx_ctl_os_drop.ack = True
    ue_flow(config, "f", rate=10, llr_eligible=True)
    api.set_config(config)
    wait_for_advance(ue_llr_cbfc_rows, utils)

    before, during, after = run_with_impairment(
        ue_traffic,
        ue_control,
        ue_counters,
        "rx_ctl_os_drop",
        "tx",
        impair_s=10,
    )

    limit = BACKPRESSURE_CASES[case]["outstanding_seq_max"]
    assert during["tx"]["tx_outstanding_seq"] <= limit
    assert ue_delta(after, before, "tx", "replayed_packet") > 0
    assert ue_delta(after, before, "rx", "rx_missing_seq") == 0
    assert ue_delta(after, before, "tx", "rx_nack_ctl_os") == 0
    assert ue_delta(after, before, "rx", "tx_nack_ctl_os") == 0
    assert_no_errors(after, before, ue_delta)
    ue_traffic.assert_no_loss()
    assert_flush_until_reinit(after, ue_control, ue_llr_cbfc_rows, utils)


def test_llr_pcs_lost_recovery(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_control,
    ue_counters,
    ue_delta,
    ue_llr_cbfc_rows,
    utils,
):
    """[llr_pcs_lost_recovery_test] a link flap takes tx out of ADVANCE into
    FLUSH, where it stays until LLR is re-initialised (IxNetwork only accepts
    that with traffic stopped); afterwards traffic runs clean again"""
    config = ue_ports_config
    configure_llr(config)
    flow = ue_flow(config, "f", rate=10, llr_eligible=True)
    api.set_config(config)
    wait_for_advance(ue_llr_cbfc_rows, utils)

    ue_traffic.start()
    time.sleep(3)
    ue_traffic.link(["rx"], "down")
    time.sleep(6)
    ue_traffic.link(["rx"], "up")

    def links_up():
        request = api.metrics_request()
        request.port.port_names = PORTS
        return all(
            p.link == "up" for p in api.get_metrics(request).port_metrics
        )

    utils.wait_for(links_up, "links up", timeout_seconds=60)
    time.sleep(3)
    flapped = ue_counters()
    ue_traffic.stop()
    assert_flush_until_reinit(flapped, ue_control, ue_llr_cbfc_rows, utils)

    flow.duration.fixed_packets.packets = 100000
    api.set_config(config)
    wait_for_advance(ue_llr_cbfc_rows, utils)
    ue_traffic.run()
    ue_traffic.assert_no_loss()
    assert_no_errors(ue_counters(), ZERO, ue_delta)


TRAFFIC_SHAPES = {
    # [llr_max_pps_minframe_test]
    "64B_line_rate": dict(size=64, rate=100, seconds=3),
    # [llr_jumbo_replay_buffer_test] (clean path)
    "9000B": dict(size=9000, rate=50),
    # [llr_frame_size_sweep_test]
    "size_sweep": dict(size=(64, 9000, 1), rate=100),
}


@pytest.mark.parametrize("shape", TRAFFIC_SHAPES)
def test_llr_traffic_shapes(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_counters,
    ue_delta,
    ue_llr_cbfc_rows,
    utils,
    shape,
):
    """a clean link stays in ADVANCE with no replay or error for minimum,
    jumbo and sweeping frame sizes at high rate"""
    config = ue_ports_config
    configure_llr(
        config, outstanding_seq_max=4095, outstanding_data_max=64000000
    )
    shape = dict(TRAFFIC_SHAPES[shape])
    ue_flow(
        config,
        "f",
        seconds=shape.pop("seconds", 10),
        llr_eligible=True,
        **shape,
    )
    api.set_config(config)
    wait_for_advance(ue_llr_cbfc_rows, utils)

    before = ZERO
    ue_traffic.run()
    after = ue_counters()

    flow = ue_traffic.flows()["f"]
    ue_traffic.assert_no_loss()
    assert ue_delta(after, before, "tx", "tx_ok") == flow.frames_tx
    for counter in (
        "tx_replay_event",
        "tx_discard",
        "rx_missing_seq",
        "rx_duplicate_seq",
        "rx_ack_nack_seq_error",
    ) + NO_ERRORS:
        assert ue_delta(after, before, "tx", counter) == 0, counter
        assert ue_delta(after, before, "rx", counter) == 0, counter
    assert after["tx"]["llr_transmit_state"] == "advance"


def test_llr_coexistence_and_replay_contents(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_control,
    ue_counters,
    ue_delta,
    ue_llr_cbfc_rows,
    utils,
):
    """[llr_coexistence_test, llr_replay_contents_test] only LLR-eligible
    frames get an LLR sequence number and are replayed; non-eligible frames
    share the link undisturbed"""
    config = ue_ports_config
    ue = configure_llr(config)
    ue.impairment.rx_ctl_os_drop.ack = True
    ue_flow(config, "llr", size=1518, rate=40, seconds=10, llr_eligible=True)
    ue_flow(
        config, "non_llr", size=512, rate=40, seconds=10, llr_eligible=False
    )
    api.set_config(config)
    wait_for_advance(ue_llr_cbfc_rows, utils)

    seq_before = ue_counters()["tx"]["tx_seq"]
    before = ZERO
    ue_traffic.run()
    after = ue_counters()
    flows = ue_traffic.flows()
    ue_traffic.assert_no_loss()
    assert ue_delta(after, before, "tx", "tx_ok") == flows["llr"].frames_tx
    seq = (seq_before + flows["llr"].frames_tx) % SEQ_SPACE
    assert after["tx"]["tx_seq"] == seq
    assert after["tx"]["tx_seq"] == after["rx"]["rx_next_seq"]

    # ACK drop while both streams run: only the eligible stream is replayed
    for flow in config.flows:
        flow.duration.continuous
    api.set_config(config)
    wait_for_advance(ue_llr_cbfc_rows, utils)
    before, _, after = run_with_impairment(
        ue_traffic, ue_control, ue_counters, "rx_ctl_os_drop", "tx"
    )
    assert ue_delta(after, before, "tx", "tx_replay_event") > 0
    assert ue_delta(after, before, "rx", "rx_duplicate_seq") > 0
    assert_no_errors(after, before, ue_delta)
    ue_traffic.assert_no_loss()


def test_llr_ctl_os_spacing(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_counters,
    ue_delta,
    ue_llr_cbfc_rows,
    utils,
):
    """[llr_ctlos_spacing_test] compliant Tx CtlOS spacing raises no Rx
    spacing error; tight spacing is flagged by the Rx spacing checks"""
    config = ue_ports_config
    ue = configure_llr(config, outstanding_data_max=2000000)
    rx_os = ue.phy.rx_control_ordered_set
    ue_flow(config, "f", size=4096, rate=100, seconds=10, llr_eligible=True)
    errors = (
        "ue_ctl_os_spacing_error",
        "llr_ack_nack_ctl_os_spacing_error",
        "ue_rx_ctl_os_frame_header_error",
        "ue_rx_ctl_os_intra_frame_spacing_error",
    )

    def rx_checks(spacing):
        rx_os.min_spacing = spacing
        rx_os.llr_ack_nack_min_spacing = spacing
        rx_os.llr_init_min_spacing = spacing

    # compliant: Rx checks at the compliant minimum
    rx_checks(400)
    tx_os = ue.phy.tx_control_ordered_set
    tx_os.llr_target_spacing = 2048
    tx_os.min_spacing = 400
    tx_os.min_spacing_at_frame_start = 256
    tx_os.min_spacing_within_frame = 2048
    api.set_config(config)
    wait_for_advance(ue_llr_cbfc_rows, utils)
    before = ZERO
    ue_traffic.run()
    after = ue_counters()
    for counter in errors:
        assert ue_delta(after, before, "rx", counter) == 0, counter

    # violation: tight Tx spacing against strict Rx checks
    rx_checks(8000)
    tx_os.llr_target_spacing = 328
    tx_os.min_spacing = 328
    tx_os.min_spacing_at_frame_start = 64
    tx_os.min_spacing_within_frame = 1024
    api.set_config(config)
    wait_for_advance(ue_llr_cbfc_rows, utils)
    before = ZERO
    ue_traffic.run()
    after = ue_counters()
    for counter in errors:
        assert ue_delta(after, before, "rx", counter) > 0, counter


def test_llr_init_data_and_initial_sequence(
    api,
    ue_ports_config,
    ue_flow,
    ue_traffic,
    ue_ixn,
    ue_counters,
    ue_delta,
    ue_llr_cbfc_rows,
    utils,
):
    """[llr_init_data_test, llr_sn_wraparound_test,
    UeLlrIpv6ReplayedFrameTimestamp] a custom INIT data value disables the RTT
    measurement; the transmit sequence starts at initial_sequence and wraps
    at 2^20 without gaps or duplicates"""
    initial = SEQ_SPACE - 1576
    packets = 5000
    config = ue_ports_config
    ue = configure_llr(config, initial_sequence=initial)
    ue.llr.init_data.value = 0xABCD
    ue.llr.replayed_frame_timestamp = "original"
    ue_flow(config, "f", rate=1, packets=packets, llr_eligible=True)
    api.set_config(config)

    for port in PORTS:
        llr = ue_ixn(port).LinkLayerRetry
        assert llr.InitData == "AB CD"
        assert llr.InitDataIsTimeStamp is False
        assert llr.InitialSequence == " ".join(
            "%02X" % b for b in initial.to_bytes(3, "big")
        )
        assert llr.ReplayedFrameTimestampMode == "original"
    wait_for_advance(ue_llr_cbfc_rows, utils)

    before = ZERO
    ue_traffic.run()
    after = ue_counters()

    ue_traffic.assert_no_loss()
    for port in PORTS:
        assert after[port]["round_trip_time_valid"] is False
        assert (
            ue_delta(after, before, port, "llr_init_echo_init_seq_mismatch")
            == 0
        )
    assert after["tx"]["tx_seq"] == (initial + packets) % SEQ_SPACE
    assert after["rx"]["rx_next_seq"] == after["tx"]["tx_seq"]
    assert ue_delta(after, before, "rx", "rx_missing_seq") == 0
    assert ue_delta(after, before, "rx", "rx_duplicate_seq") == 0
