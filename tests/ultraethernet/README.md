# Ultra Ethernet (UEC) tests for snappi-ixnetwork

Tests for the Ultra Ethernet link layer support in
[`snappi_ixnetwork/ultraethernet.py`](../../snappi_ixnetwork/ultraethernet.py).
They configure UE through the snappi `config.ultra_ethernet` model and validate
the result on IxNetwork (RESTpy read-back), through snappi control and metrics,
and with traffic.

## Setup

| Item | Requirement |
|---|---|
| snappi | 1.68.0 wheel with the UE model changes (`cbfc_vc`, `drain_rate`, `init_data`, `vc_status`, ... see [model findings](#findings-that-need-model-changes)) |
| ixnetwork-restpy | 27.0.2711.16 or later (contains CBFC and `configElement/ue`); the public PyPI build has no CBFC |
| IxNetwork | 27.0 (validated on 27.0.2711.16) |
| Ports | two UE-capable ports (e.g. `INPT-800-4P-OSFP-BT+UE`) **cabled back-to-back** |

Set the two ports in [`tests/settings.json`](../settings.json), then run:

```sh
python3 -m pytest tests/ultraethernet -v                                   # everything, ~1h 45m
python3 -m pytest tests/ultraethernet/test_ue_quick_start.py \
    tests/ultraethernet/test_ue_config_and_stats.py \
    tests/ultraethernet/test_ue_cbfc_vcs.py -v                             # core tests, ~7 min
```

All tests are skipped by default (`pytestmark = pytest.mark.skip(...)` at the
top of each test file) because CI has no Ultra Ethernet capable ports. Remove
that line from the files you want to run on hardware.

| File | Tests | Purpose |
|---|---|---|
| `test_ue_quick_start.py` | 2 | minimal config and validation errors |
| `test_ue_config_and_stats.py` | 4 | config read-back, LLR and impairment control, healthy LLR link |
| `test_ue_cbfc_vcs.py` | 3 | CBFC/VC read-back, control errors, CBFC traffic |
| `test_ue_llr_scenarios.py` | 27 | LLR scenarios from the regression suite (`LLR/b2b/26.5`) |
| `test_ue_cbfc_scenarios.py` | 29 | CBFC scenarios from the regression suite (`CBFC/b2b/26.6`) |
| `test_ue_llr_cbfc_scenarios.py` | 7 | LLR + CBFC acceptance tests (`LLR_CBFC/b2b/26.6`, AT-1..AT-9) |

Scenario test docstrings start with the regression script(s) they reproduce,
e.g. `[llr_seq_jump_test, UeLlrIpv6SeqJumpTest]`. PFC/PAUSE scenarios are out
of scope.

Shared fixtures live in [`conftest.py`](conftest.py):

| Fixture | Purpose |
|---|---|
| `ue_b2b_config` | tx/rx ports plus a port flow: Ethernet / VLAN (PCP 3, VLAN 100) / IPv4, 512 B, 1% rate, 100,000 packets, flow metrics on. No `layer1` block, so ports keep their native speed. |
| `ue_ports_config` | tx/rx ports only; scenario tests add their own UE config and flows. |
| `ue_flow(config, name, ...)` | adds an Ethernet[/VLAN]/IPv4\|IPv6 flow (`size`, `rate`, `packets` or `seconds`, `pcp`, `dscp`, `llr_eligible`, `cbfc_vc`). `seconds` is turned into a fixed packet count at 800G. |
| `ue_traffic` | `start`, `stop`, `run` (start + wait), `wait`, `flows`, `assert_no_loss`, `link`. Waiting means all flows stopped with stable counters **and** the IxNetwork traffic state no longer `started` (otherwise the next `set_config` is refused). |
| `ue_ixn(port)` | returns `/vport/ultraEthernet` for a port for RESTpy read-back |
| `ue_metrics(choice, port_names, column_names)` | fetches `ultra_ethernet` metrics rows |
| `ue_llr_cbfc_rows(column_names)` | `llr_cbfc_stat` rows keyed by port name |
| `ue_counters()` | all `llr_cbfc_stat` values as `{port: {column: value}}` |
| `ue_vc_rows(choice, port_names)` | `sender_vc_stat` / `receiver_vc_stat` rows keyed by `(port, vc_id)` |
| `ue_delta(after, before, port, column)` | counter difference between two `ue_counters()` snapshots |
| `ue_control(choice, **fields)` | sets an `ultra_ethernet` control state |

## Tests

### `test_ue_quick_start.py`

| Test | Traffic | What it covers |
|---|---|---|
| `test_ue_minimal_config` | no | PHY defaults (`OCode` `0x6`), LLR local+remote enable, CBFC sender and receiver with one lossless VC mapped to PCP 3 on both ports; read-back of `Enable`, `VcCount`, `VcMode`, `VcVlanPcpMappingDEI0`. |
| `test_ue_validation` | no | 400 errors before anything is pushed: a port in two `ultra_ethernet` instances, a `credit_size` outside the IxNetwork cell sizes, and more than 4 lossless VCs. |

### `test_ue_config_and_stats.py`

| Test | Traffic | What it covers |
|---|---|---|
| `test_ue_config_readback` | no | Every PHY field with non-default values: `o_code` int→`"0xA"`, all tx control ordered set spacings, CF min/max timers. Rx checks: set (including the legal value `0`) enables the check, unset disables it. Every LLR field, including `replay_count_max`→`ReplayCtMax` and `best_effort`→`bestEffort`. Impairment parameters (sequence jump, generate NACK→`LlrRxFrameDrop`, signed ACK/NACK delta, `tx_ctl_os_drop.ack`/`.cf`, delay). Configuring an impairment does not start it. No `cbfc` block leaves CBFC disabled. `flow.ultra_ethernet.llr_eligible`→`configElement/ue.LlrEligible`. |
| `test_ue_llr_control` | no | All six `llr` control states (`local/remote_enable/disable`, `enable_all`, `disable_all`) on a named instance and on all instances (empty names); 400 for an unknown instance. |
| `test_ue_impairment_control` | no | `impairment_stat` reports only configured impairments (`not_running`); `start`/`stop` on one port; `start_all`/`stop_all` on every UE port; 400 when starting an impairment that is not configured. |
| `test_ue_llr_traffic_and_stats` | **yes** | LLR on both ports with an LLR-eligible flow. Uses the healthy-link checks of the UEC regression suite: zero loss; `llr_mode_local/remote == on`; `llr_transmit_state == advance`; `llr_ack_nack_transmit_state == send_acks`; `round_trip_time_valid` with `round_trip_time_ns > 0`; ACK CtlOS exchanged both ways; NACK, replay, poisoned, bad, missing and duplicate counters all 0; `tx_ok − replayed_packet == rx_expected_seq_good`; `tx_seq == rx_next_seq`; `column_names` filtering. |

### `test_ue_cbfc_vcs.py`

| Test | Traffic | What it covers |
|---|---|---|
| `test_ue_cbfc_vc_config` | no | Sender `per_vc` and receiver `per_port` (total credits) with 4 lossless VCs (the platform maximum) and 1 best-effort VC on both ports. Read-back of cell size, packet overhead, protocol/priority, CC message timer, company id, MACs, `generation=auto`→Type 1 only, receiver CC min/max spacing, L1 `EnableCreditBasedFlowControl`, every VC's mode, mapping and per-VC credit limit. `sender_vc_stat`/`receiver_vc_stat` return one row per VC with the IxNetwork `vc_status`; `drain_rate_actual` only where a drain rate is set; column filtering; `cbfc` control states. |
| `test_ue_cbfc_unconfigured_direction` | no | Enabling a CBFC direction that is not configured is a 400 error. |
| `test_ue_cbfc_traffic_and_stats` | **yes** | Sender on tx and receiver on rx (as in the regression suite), `generation=all`. Zero loss; CC_Update Type 1/2 and CF_Update exchanged in both directions; no excess-credit, credit-limit or lost-credit errors; the PCP 3 flow is charged to lossless VC 0 at both ends with exactly `packets × size / credit_size` credits (800,000); sender and receiver agree; every consumed credit is freed (CF compared modulo 2^15 because the CF counters are 15-bit cyclic). |

### `test_ue_llr_scenarios.py` (all need traffic)

| Test | Regression script(s) | What it covers |
|---|---|---|
| `test_llr_bidirectional` | `llr_bidirectional_test` | LLR runs independently in each direction. |
| `test_llr_frame_sequence_jump` [10, 20] | `llr_seq_jump_test`, `llr_burst_drop_recovery_test`, `UeLlrIpv6SeqJumpTest` | A sequence gap is NACKed and replayed without loss. |
| `test_llr_frame_crc_error` | `llr_crc_test`, `UeLlrCrc`, `llr_jumbo_replay_buffer_test` | A bad-CRC frame is rejected and recovered by NACK + replay. |
| `test_llr_poisoned_crc_error` | `llr_poisoned_crc_test`, `UeLlr*PoisonedCrc` | Poisoned frames are counted at both ends and not replayed. |
| `test_llr_generate_nack` | `UeLlr_ipv6_traffic_RxFrameDrop`, `llr_impairment_test` | An rx-generated NACK triggers a replay. |
| `test_llr_ack_nack_incorrect_sequence_number` | `llr_ack_seq_error_test`, `llr_ack_nack_seq_error_test`, `UeLlrIpv4AckIncorrectSeq` | A wrong ACK sequence is detected and ignored. |
| `test_llr_ack_sequence_freeze` | `UeLlrIpv6AckSeqFreezeTest` | A frozen ACK sequence makes tx replay `replay_count_max` times, then FLUSH. |
| `test_llr_tx_force_replay` | `llr_tx_force_replay_test` | A forced replay gives rx duplicates and no loss. |
| `test_llr_init_echo_incorrect_content` | `UeLlrIpv6InitEchoError`, `llr_init_echo_seq_error_test` | tx stays in INIT until the INIT_ECHO is correct again. |
| `test_llr_tx_ctl_os_drop` | `llr_tx_ctlos_drop_test` | Dropped ACKs are recovered by the replay timer. |
| `test_llr_replay_timer` | `llr_replay_timer_test`, `llr_100pct_no_loss_replay_test` | Timer-driven replays, with no NACK. |
| `test_llr_tx_ctl_os_delay` | `llr_ctlos_delay_timer_test` | Delayed ACKs inside the replay timer cause no replay. |
| `test_llr_rx_ctl_os_drop_types` | `llr_ctlos_drop_types_test` | INIT / INIT_ECHO drops hold INIT; NACK drops fall back to the timer. |
| `test_llr_replay_count_flush` [discard, block, reinit_on_discard] | `llr_replay_flush_test`, `llr_flush_block_test`, `llr_reinit_on_discard_test` | FLUSH behaviour per `flush_behavior` / `re_init_on_discard`. |
| `test_llr_data_age_timer` | `llr_data_age_timer_test` | The data age timer forces FLUSH. |
| `test_llr_outstanding_backpressure` [seq, data] | (outstanding limits) | tx stops at `outstanding_seq_max` / `outstanding_data_max`. |
| `test_llr_pcs_lost_recovery` | `llr_pcs_lost_recovery_test` | A link flap gives FLUSH until LLR is re-initialised. |
| `test_llr_traffic_shapes` [64B, 9000B, sweep] | (line-rate sizes) | A clean link stays in ADVANCE for any frame size. |
| `test_llr_coexistence_and_replay_contents` | `llr_coexistence_test`, `llr_replay_contents_test` | Only LLR-eligible frames are sequenced and replayed (`flow.ultra_ethernet.llr_eligible`). |
| `test_llr_ctl_os_spacing` | `llr_ctlos_spacing_test` | Tx CtlOS spacing against the Rx spacing checks. |
| `test_llr_init_data_and_initial_sequence` | `llr_init_data_test`, `llr_sn_wraparound_test`, `UeLlrIpv6ReplayedFrameTimestamp` | `init_data` value vs timestamp, `initial_sequence`, `replayed_frame_timestamp`. |

### `test_ue_cbfc_scenarios.py` (all need traffic)

| Test | Regression script(s) | What it covers |
|---|---|---|
| `test_cbfc_sender_vc_mapping` [4 mappings / limit modes] | `UeCbfcSender{VLAN,DSCP}MappingPer{Port,VC}`, `sample_UECBFCBasic` | Flows are charged to the VC whose PCP/DSCP mapping matches; exact credits at both ends. |
| `test_cbfc_receiver_only_classification` [vlan, dscp] | `UeCbfcReceiver{VLAN,DSCP}MappingPer{Port,VC}` | With no sender, the receiver still classifies by header and frees the credits. |
| `test_cbfc_receiver_priority` [vlan, dscp] | `UeCbfcReceiverPriority*` | VLAN+DSCP mapping with priority. **xfail**: IxNetwork ignores DSCP on VLAN-tagged frames. |
| `test_cbfc_flow_vc_assignment` | (model M1) | `flow.ultra_ethernet.cbfc_vc` auto / manual / none, plus a 400 for an unknown manual VC. |
| `test_cbfc_cc_message_generation` [vc_0_15, vc_16_31, all, none] | `UEC_CBFC_*_Type1_Type2_CCMscg`, `*_CreditRecollection`, `*_CC_CF` | Which CC_Update types are sent per `generation`, over 32 VCs. |
| `test_cbfc_cc_company_id` [match, mismatch] | `UECBFCCCID` | The receiver only accepts the expected CC company id. |
| `test_cbfc_cc_timer_and_spacing_checks` | `UECBFCCcMsgTimer` | CC timer vs receiver min/max spacing checks. |
| `test_cbfc_phy_o_code` [match, mismatch] | `UECBFCPhyOCode` | CF_Update is only accepted with matching O-codes. |
| `test_cbfc_credit_size_and_packet_overhead` [5 combinations] | `UEC_CBFC_cellSizePktOverhaed*` | Credits charged per frame = ceil((size + overhead) / credit_size). |
| `test_cbfc_credit_limit_exceeded_and_clear` | `UEC_CBFC_PerVC_CreditExceededLimitError` | Credit-limit error latch, then `clear_receiver_errors`. |
| `test_cbfc_lost_credit` | `UEC_CBFC_*_LostCreditError` | A sender restart while the receiver holds credits gives `lost_credit_err` / `vc_status` Error. |
| `test_cbfc_cf_update_drop` [drop at receiver tx, drop at sender rx] | (CF loss) | Without CF_Update the sender stalls at its limit, then resumes without loss. |
| `test_cbfc_drain_rate` | `UEC_CBFC_*_DrainRate` | Receiver `drain_rate` and `drain_rate_actual`; drain 0 stops the sender at its limit. |
| `test_cbfc_lossless_and_lossy_vcs` | `UEC_CBFC_PerVC_LosslessLossy_FixedDuration`, `*_PerPort_LosslessLossy_Continuous` | 4 lossless + 8 best-effort VCs; only lossless VCs are credited. |

### `test_ue_llr_cbfc_scenarios.py` (all need traffic)

LLR on both ports, CBFC sender on tx and receiver on rx.

| Test | Regression | What it covers |
|---|---|---|
| `test_llr_cbfc_mixed_type_b_and_type_d` | AT-2 | Non-LLR (Type-B) and LLR-eligible (Type-D) lossless VCs; a sequence gap is replayed on the LLR path only, and replays are not charged credits again. |
| `test_llr_cbfc_force_replay_shared_port_pool` | AT-4 | Forced replays with 4 lossless VCs on a per-port credit pool; no VC is charged twice. |
| `test_llr_cbfc_dscp_auto_vc_selection` [ipv4, ipv6] | AT-5, AT-6 | DSCP auto VC selection across 4 lossless + 4 lossy VCs with LLR. |
| `test_llr_cbfc_replay_after_credit_exhaustion` | AT-1 | Drain rate 0: the sender stops at the credit limit, and a gap near the end is still replayed. |
| `test_llr_cbfc_cc_update_llr_eligible` [True, False] | AT-7, AT-9 | `cc_message.llr_eligible`: CC_Updates share the LLR sequence space (counted in `tx_ok`) only when eligible. |

Impairments always start **after** traffic: traffic start clears the UE
counters, and a one-shot impairment's `skip_count` also counts LLR-eligible
CC_Updates, so an impairment started earlier can fire before any data.

### Not reproducible with the current model

| Regression scenario | Why |
|---|---|
| PCS / preamble capture (`pcs_capture_trigger_*` ×10, `UeLlrIpv6PreambleCapture`; capture checks in AT-7/AT-8 and the CBFC CCID / MAC / O-code scripts) | snappi capture has no PCS-level or preamble capture, and no CtlOS triggers or filters. |
| FEC error insertion | No model field. |
| Bad-CRC traffic from the traffic generator | No model field; CRC errors are covered with `llr_frame_crc_error`. |
| Runtime drain-rate change, excess-credit-freed generation | No model control. |
| PFC / PAUSE | Out of scope for this round. |

## Behaviour verified on hardware

These were found while running the tests against IxNetwork 27.0 and are
handled by the converter. They are listed here because they are not obvious
from the model or the RESTpy documentation.

| Behaviour | Handling |
|---|---|
| Streams are **not** bound to a CBFC VC unless `configElement/ue.CbfcVcAssignmentMode` is set; the IxNetwork default is `none`, so the sender charges no credits. | Set from `flow.ultra_ethernet.cbfc_vc` (default `auto`: VC matched by PCP/DSCP/ESUN headers; `manual` writes `CbfcManualVcId`). |
| LLR round-trip time is only measured when `InitDataIsTimeStamp` is on (default off). | Driven by `llr.init_data`: `timestamp` (default) sets it on; `value` writes `InitData` and disables RTT. |
| LLR INIT (and the RTT measurement) only runs when LLR is enabled, so settings did not take effect on reused ports. | `set_config` disables LLR before applying the requested state. |
| Raising `vcCount` creates lossless VCs, re-committing a VC as lossless fails once 4 lossless VCs exist, and a VLAN/DSCP value can belong to only one VC. | VCs are first reset to best effort with empty mappings, then written with their real settings. |
| Changing VCs while a CBFC sender/receiver pair is live can leave the sender in `Error` (lost credits), so traffic sends nothing. | CBFC is disabled while VCs are applied, then the receivers are enabled before the senders. |
| Impairments started under the previous config keep running after a new config. | `set_config` stops all UE impairments on UE ports first. |
| A receiver VC's drain rate defaults to 20% in IxNetwork. | Unset `drain_rate` is written as 100% (the model says "frees as fast as it receives"). |
| JSON import errors on UE nodes were only warnings, so `set_config` succeeded with settings not applied. | Any import error on a UE node fails `set_config` with a 400. |
| The `UEC LLR & CBFC Statistics` view ships with data collection off, reports `TotalRows = 0`, and RESTpy caches the view data. | Collection is enabled at `set_config`/`get_metrics`; readiness is polled on `RowCount` with a fresh view each time. |
| `LLR Transmit State` reports `LLR_OFF` for off; other states are upper case (`ADVANCE`, `SEND_ACKS`). | Values are normalised and checked against the model enum; unknown values are dropped with a warning. |
| `InitRttNs` is fractional (`"802.5"`) or `"N/A"`; state booleans are `"Yes"`/`"No"`. | Parsed as a float (`round_trip_time_ns`); `N/A` is omitted. |
| CtlOS spacing is rounded up to an 8-byte boundary (500 → 504). | Not changed by the converter; tests use 8-byte aligned values. |
| VC mappings read back in range form (`"(0-2),7"`). | Read-back only; tests compare the expanded value sets. |

### Hardware behaviour that affects test design

These aren't converter issues, but tests must allow for them.

| Behaviour | Consequence for tests |
|---|---|
| Traffic start (`ClearPortsAndTrafficStats`) also clears the UE LLR/CBFC counters; `set_config` clears the CBFC VC counters. | Counters read after a run cover that run only. Impairment snapshots are taken after traffic starts. |
| IxNetwork refuses LLR enable/disable while traffic runs, and `set_config` while the traffic state is `started`. | `ue_traffic` waits for the traffic state to stop. |
| Once `replay_count_max` is reached, tx stays in FLUSH until LLR is re-initialised (unless `re_init_on_discard`). | Recovery tests re-initialise LLR via `control.ultra_ethernet.llr`. |
| A one-shot impairment's `skip_count` counts every LLR-sequenced frame, including LLR-eligible CC_Updates; impairments take a moment to arm. | Start impairments during traffic, and wait before an INIT handshake. |
| `llr_frame_sequence_jump` caps the gap at 10; `llr_generate_nack` delivers the replayed frames twice to the MAC (rx > tx). | Expected values allow for this. |
| CBFC counters are cyclic (CC 20-bit, CF 15-bit). 64 B frames are charged more credits than their size implies. | Compare modulo, and use frames of at least 128 B for credit maths. |
| CF_Update credits are freed for every VC whatever the CC `generation`; `generation` only selects which CC_Update types are sent. | Assert the CC type counters, not the per-VC freeing. |
| A manual `cbfc_vc` that doesn't match the header leaves sender and receiver accounting out of step, and traffic stalls. | Use a matching header with manual VCs. |
| `clear_receiver_errors` clears a latched credit-limit error only after the condition has drained; it doesn't clear lost-credit. | Tests drain before clearing. |
| Drain rate has about 2.4% granularity (50 reads back as 51.2). | Compare `drain_rate_actual` with a tolerance. |
| With a VLAN+DSCP mapping the receiver classifies VLAN-tagged frames by VLAN only (suspected IxNetwork defect). | `test_cbfc_receiver_priority` is `xfail(strict=True)`. |
| Flow stats refresh more slowly than a 2 s poll. | A stall needs several unchanged reads. |

## Findings that need model changes

Status against the snappi 1.68.0 wheel with the UE model changes: **M1–M8 and
M11 are in the model and implemented by the converter**; M9 and M10 are open.

| # | Finding | Evidence | Suggested model change | Status |
|---|---|---|---|---|
| M1 | **No way to pick the CBFC VC of a flow.** The model relies on header-based matching. IxNetwork also supports a fixed VC (`CbfcVcAssignmentMode=manual` + `CbfcManualVcId`), which most CBFC regression scripts use, and `none` (outside CBFC). | 23 regression scripts use `manual`, 13 `auto`, 6 `none`. | Add `flow.ultra_ethernet.cbfc_vc` as a choice: `auto` (default) \| `manual {vc_id}` \| `none`. | Done (`cbfc_vc`) |
| M2 | **Receiver VC drain rate is not modelled.** It controls how fast the receiver frees credits and is the main knob for credit exhaustion, credit-limit-exceeded and drain-rate scenarios. | `VCConfig.VcDrainRate` (read-only `VcDrainRateActual`); set in 38 CBFC / LLR+CBFC regression files. | Add `drain_rate` to receiver virtual channels and `drain_rate_actual` to `receiver_vc_stat`. | Done |
| M3 | **`vc_state` does not match IxNetwork.** The model enum is `{best_effort, lossless}` (the VC mode), but IxNetwork's VC `State.VcState` is an operational status (`Operational`). The converter currently reports the configured mode. | Live read-back of `VcState`. | Either rename to `vc_mode`, or add an operational state enum. | Done (`vc_status`) |
| M4 | **LLR INIT data is not modelled.** `InitData`, `InitialSequence`, `InitDataIsTimeStamp` are fixed by the converter (timestamp on, needed for RTT), so a custom INIT value or initial sequence cannot be tested. | RESTpy `LinkLayerRetry`; regression `test.llr_init_data_test.py`. | Add `llr.init_data` as a choice `timestamp` (default) \| `value {hex}`, plus `initial_sequence`. | Done |
| M5 | **Replayed frame timestamp mode is not modelled.** | `ReplayedFrameTimestampMode {current, original}`; regression `test.UeLlrIpv6ReplayedFrameTimestamp.py`. | Add `llr.replayed_frame_timestamp` `{current, original}`. | Done |
| M6 | **Sender-level LLR eligibility of CBFC CC frames is not modelled.** | `CbfcSender.LlrEligible`; regression LLR+CBFC AT-1, AT-7, AT-8, AT-9. | Add `cbfc.sender.cc_message.llr_eligible`. | Done |
| M7 | **20 LLR counters in the view have no model field**, including the flush/reinit causes needed to verify LLR timer and flush scenarios. | `LLR Tx ACK/NACK/INIT/INIT_ECHO Last Seq`, `LLR Rx INIT/INIT_ECHO/ACK/NACK Sequence`, `LLR Tx ACK/NACK/INIT/INIT_ECHO CtlOS Dropped`, `LLR Init Complete`, `LLR Replayed NACK`, `LLR Replay Timer Expired`, `LLR Flush PCS Timer Expired`, `LLR Flush Data Age Timer Expired`, `LLR Flush Max Replay Count Expired`, `LLR Reinit From Flush`, `LLR Window Error`. | Add them to `UltraEthernet.LlrCbfc.Metric` and the request column enum. | Done |
| M8 | **Sticky CBFC receiver errors cannot be cleared.** | Vport operation `ClearCbfcReceiverCLError`. | Add `clear_errors` to `State.UltraEthernet.Cbfc.state`. | Done (`clear_receiver_errors`) |
| M9 | **`credit_size` range does not reflect the platform.** The model allows any integer 32..2048; IxNetwork only accepts 32, 56, 64, 128, 256, 512, 1024, 2048. The converter rejects other values with a 400. | RESTpy `cellSize` enum. | Make `credit_size` an enum, or document the allowed values. | Open |
| M10 | **Other platform limits are not visible in the model:** at most 4 lossless VCs per direction (model allows 32 VCs); CtlOS spacing has 8-byte granularity; `outstanding_seq_max` maximum depends on port speed (model allows 524288). | IxNetwork commit errors; live read-back. | Document the limits in the field descriptions. | Open |
| M11 | **`round_trip_time_ns` is an integer, but IxNetwork measures fractions of a ns** (e.g. 802.5 ns). The converter rounds. | Live `InitRttNs`. | Use a float, or report in picoseconds. | Done (float) |

Further gaps found while porting the regression suite (no model support yet): PCS/preamble capture with CtlOS triggers and filters; FEC error insertion; bad-CRC traffic; runtime drain-rate change; excess-credit-freed generation.
