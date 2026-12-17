import json
import re
import time

import snappi

from snappi_ixnetwork.exceptions import SnappiIxnException
from snappi_ixnetwork.logger import get_ixnet_logger
from snappi_ixnetwork.timer import Timer


class UltraEthernet(object):
    """Transforms config.ultra_ethernet (PHY, LLR, CBFC, impairments) into
    /vport/ultraEthernet and serves the ultra_ethernet control/metrics choices.
    """

    _LLR_BEHAVIOR = {
        "discard": "discard",
        "block": "block",
        "best_effort": "bestEffort",
    }

    # model name: (RESTpy child property, xpath segment / start-stop enum,
    #              {model field: IxN attr})
    _IMPAIRMENTS = {
        "llr_frame_sequence_jump": (
            "LlrFrameSeqJump",
            "llrFrameSeqJump",
            {"skip_count": "skipCount", "delta_error": "deltaError"},
        ),
        "llr_frame_crc_error": (
            "LlrFrameCrcError",
            "llrFrameCrcError",
            {"skip_count": "skipCount"},
        ),
        "llr_poisoned_crc_error": (
            "LlrFramePoisonedCrc",
            "llrFramePoisonedCrc",
            {"skip_count": "skipCount"},
        ),
        "llr_init_echo_incorrect_content": (
            "LlrInitEchoError",
            "llrInitEchoError",
            {
                "incorrect_sequence_number": "enableIncorrectSequenceNumber",
                "incorrect_data_value": "enableIncorrectDataValue",
            },
        ),
        "llr_generate_nack": (
            "LlrRxFrameDrop",
            "llrRxFrameDrop",
            {
                "skip_count": "skipCount",
                "simulated_frame_loss_count": "simulatedFrameLossCount",
            },
        ),
        "llr_ack_nack_incorrect_sequence_number": (
            "LlrAckNackSequence",
            "llrAckNackSequence",
            {
                "skip_count": "skipCount",
                "ctl_os_type": "ctlOSType",
                "delta_sequence_number": "deltaSequenceNumber",
            },
        ),
        "llr_ack_sequence_freeze": (
            "LlrAckSequenceFreeze",
            "llrAckSequenceFreeze",
            {"skip_count": "skipCount"},
        ),
        "llr_tx_force_replay": (
            "LlrTxForceReplay",
            "llrTxForceReplay",
            {"skip_count": "skipCount"},
        ),
        "tx_ctl_os_drop": (
            "TxCtlOSDrop",
            "txCtlOSDrop",
            {
                "init_echo": "enableDropInitEcho",
                "init": "enableDropInit",
                "ack": "enableDropAck",
                "nack": "enableDropNack",
                "cf": "enableDropCF",
            },
        ),
        "rx_ctl_os_drop": (
            "RxCtlOSDrop",
            "rxCtlOSDrop",
            {
                "init_echo": "enableDropInitEcho",
                "init": "enableDropInit",
                "ack": "enableDropAck",
                "nack": "enableDropNack",
                "cf": "enableDropCF",
            },
        ),
        "tx_ctl_os_delay": (
            "TxCtlOSDelay",
            "txCtlOSDelay",
            {"delay": "delayNs"},
        ),
    }

    # rx_control_ordered_set field: (enable attr, value attr)
    _PHY_RX_CHECKS = {
        "min_spacing": ("rxValEnableCtlosMinSpacing", "rxValCtlosMinSpacing"),
        "llr_init_min_spacing": (
            "rxValEnableLlrMinInit",
            "rxValLlrMinInitInterval",
        ),
        "llr_ack_nack_min_spacing": (
            "rxValEnableLlrAckNack",
            "rxValLlrAckNackSpacing",
        ),
        "cf_min_spacing": ("rxValEnableCfUpdate", "rxValCfUpdateSpacing"),
    }

    _MAPPING_TO_PROTOCOLS = {
        "vlan_pcp_dei": ["vlan"],
        "ipv4_dscp": ["ipv4"],
        "ipv6_dscp": ["ipv6"],
        "vlan_pcp_dei_and_ipv4_dscp": ["vlan", "ipv4"],
        "vlan_pcp_dei_and_ipv6_dscp": ["vlan", "ipv6"],
        "esun_cos": ["esun"],
        "vlan_pcp_dei_and_esun_cos": ["vlan", "esun"],
    }

    _MAPPING_TO_CLASSIFIERS = {
        "vlan_pcp_dei": {"vlan_pcp_dei"},
        "ipv4_dscp": {"ipv4_dscp"},
        "ipv6_dscp": {"ipv6_dscp"},
        "vlan_pcp_dei_and_ipv4_dscp": {"vlan_pcp_dei", "ipv4_dscp"},
        "vlan_pcp_dei_and_ipv6_dscp": {"vlan_pcp_dei", "ipv6_dscp"},
        "esun_cos": {"esun_cos"},
        "vlan_pcp_dei_and_esun_cos": {"vlan_pcp_dei", "esun_cos"},
    }

    _PRIORITY = {
        "vlan_pcp_dei": "vlanPcpDei",
        "ipv4_dscp": "dscp",
        "ipv6_dscp": "dscp",
        "esun_cos": "esunCos",
    }

    _CREDIT_MODE = {"per_port": "perPort", "per_vc": "perVC"}

    _VC_MODE = {"best_effort": "bestEffort", "lossless": "lossLess"}

    _CELL_SIZES = (32, 56, 64, 128, 256, 512, 1024, 2048)

    _RESERVED_ETHER_TYPES = (
        0x0800,
        0x0806,
        0x8035,
        0x8100,
        0x8137,
        0x8808,
        0x8809,
        0x8847,
        0x8848,
        0x86DD,
        0x8906,
        0xFFF0,
    )

    _MAX_VCS = 32
    _MAX_LOSSLESS_VCS = 4

    _TEST_STATE = {
        "notRunning": "not_running",
        "running": "running",
        "stopping": "stopping",
        "error": "error",
    }

    _LLR_STATE = {
        "local_enable": {"LocalEnable": True},
        "local_disable": {"LocalEnable": False},
        "remote_enable": {"RemoteEnable": True},
        "remote_disable": {"RemoteEnable": False},
        "enable_all": {"LocalEnable": True, "RemoteEnable": True},
        "disable_all": {"LocalEnable": False, "RemoteEnable": False},
    }

    # state: (enable sender?, enable receiver?) - None leaves it untouched
    _CBFC_STATE = {
        "sender_enable": (True, None),
        "sender_disable": (False, None),
        "receiver_enable": (None, True),
        "receiver_disable": (None, False),
        "enable_all": (True, True),
        "disable_all": (False, False),
        "clear_receiver_errors": (None, None),
    }

    _LLR_CBFC_VIEW = "UEC LLR & CBFC Statistics"

    _ENUM_COLUMNS = (
        "llr_mode_local",
        "llr_mode_remote",
        "llr_transmit_state",
        "llr_ack_nack_transmit_state",
    )

    # model metric field: StatViewer column; RTT fields come from RESTpy
    _LLR_CBFC_COLUMNS = {
        "llr_mode_local": "LLR Mode Local",
        "llr_mode_remote": "LLR Mode Remote",
        "llr_transmit_state": "LLR Transmit State",
        "llr_ack_nack_transmit_state": "LLR ACK/NACK Transmit State",
        "mean_time_between_phy_errors": "Mean Time Between PHY Errors (s)",
        "tx_init_ctl_os": "LLR Tx INIT CtlOS",
        "tx_init_echo_ctl_os": "LLR Tx INIT_ECHO CtlOS",
        "tx_ack_ctl_os": "LLR Tx ACK CtlOS",
        "tx_nack_ctl_os": "LLR Tx NACK CtlOS",
        "tx_discard": "LLR Tx Discard",
        "tx_ok": "LLR Tx OK",
        "tx_poisoned": "LLR Tx Poisoned",
        "tx_replay_event": "LLR Tx Replay Event",
        "replayed_packet": "LLR Tx Replayed Frames",
        "replayed_byte": "LLR Tx Replayed Bytes",
        "tx_seq": "LLR Tx Seq",
        "tx_outstanding_seq": "LLR Tx Outstanding Seq",
        "rx_init_ctl_os": "LLR Rx INIT CtlOS",
        "rx_init_echo_ctl_os": "LLR Rx INIT_ECHO CtlOS",
        "rx_ack_ctl_os": "LLR Rx ACK CtlOS",
        "rx_nack_ctl_os": "LLR Rx NACK CtlOS",
        "rx_ack_nack_seq_error": "LLR Rx ACK NACK Seq Error",
        "rx_ok": "LLR Rx OK",
        "rx_poisoned": "LLR Rx Poisoned",
        "rx_bad": "LLR Rx Bad",
        "rx_expected_seq_good": "LLR Rx Expected Seq Good",
        "rx_expected_seq_poisoned": "LLR Rx Expected Seq Poisoned",
        "rx_expected_seq_bad": "LLR Rx Expected Seq Bad",
        "rx_missing_seq": "LLR Rx Missing Seq",
        "rx_duplicate_seq": "LLR Rx Duplicate Seq",
        "rx_replay": "LLR Rx Replay",
        "rx_next_seq": "LLR Rx Next Seq",
        "tx_ack_ctl_os_dropped": "LLR Tx ACK CtlOS Dropped",
        "tx_nack_ctl_os_dropped": "LLR Tx NACK CtlOS Dropped",
        "tx_init_ctl_os_dropped": "LLR Tx INIT CtlOS Dropped",
        "tx_init_echo_ctl_os_dropped": "LLR Tx INIT_ECHO CtlOS Dropped",
        "tx_ack_last_seq": "LLR Tx ACK Last Seq",
        "tx_nack_last_seq": "LLR Tx NACK Last Seq",
        "tx_init_last_seq": "LLR Tx INIT Last Seq",
        "tx_init_echo_last_seq": "LLR Tx INIT_ECHO Last Seq",
        "rx_ack_seq": "LLR Rx ACK Sequence",
        "rx_nack_seq": "LLR Rx NACK Sequence",
        "rx_init_seq": "LLR Rx INIT Sequence",
        "rx_init_echo_seq": "LLR Rx INIT_ECHO Sequence",
        "init_complete": "LLR Init Complete",
        "replayed_nack": "LLR Replayed NACK",
        "replay_timer_expired": "LLR Replay Timer Expired",
        "flush_pcs_lost_status_timer_expired": "LLR Flush PCS Timer Expired",
        "flush_data_age_timer_expired": "LLR Flush Data Age Timer Expired",
        "flush_replay_count_max_reached": "LLR Flush Max Replay Count Expired",
        "re_init_from_flush": "LLR Reinit From Flush",
        "window_error": "LLR Window Error",
        "llr_init_ctl_os_spacing_min": "LLR INIT CtlOS Spacing Min",
        "llr_init_ctl_os_spacing_error": "LLR INIT CtlOS Spacing Error",
        "llr_ack_nack_ctl_os_spacing_min": "LLR ACK NACK CtlOS Spacing Min",
        "llr_ack_nack_ctl_os_spacing_error": (
            "LLR ACK NACK CtlOS Spacing Error"
        ),
        "llr_init_echo_init_seq_mismatch": "LLR INIT_ECHO Init_Seq Mismatch",
        "rx_ack_ctl_os_dropped": "LLR Rx ACK CtlOS Dropped",
        "rx_nack_ctl_os_dropped": "LLR Rx NACK CtlOS Dropped",
        "rx_init_ctl_os_dropped": "LLR Rx INIT CtlOS Dropped",
        "rx_init_echo_ctl_os_dropped": "LLR Rx INIT_ECHO CtlOS Dropped",
        "ue_rx_ctl_os_frame_header_error": (
            "UE Rx CtlOS Frame Header Spacing Error"
        ),
        "ue_rx_ctl_os_intra_frame_spacing_error": (
            "UE Rx CtlOS Intra-Frame Spacing Error"
        ),
        "ue_ctl_os_spacing_min": "UE CtlOS Spacing Min",
        "ue_ctl_os_spacing_error": "UE CtlOS Spacing Error",
        "cbfc_tx_cf_update_ctl_os": "CBFC Tx CF_Update CtlOS",
        "cbfc_tx_cf_update_dropped": "CBFC Tx CF_Update Dropped",
        "cbfc_tx_cc_update_type_1": "CBFC Tx CC_Update Type 1",
        "cbfc_tx_cc_update_type_2": "CBFC Tx CC_Update Type 2",
        "cbfc_rx_cf_update_ctl_os": "CBFC Rx CF_Update CtlOS",
        "cbfc_rx_cf_update_dropped": "CBFC Rx CF_Update Dropped",
        "cbfc_rx_cf_update_ctl_os_spacing_min": (
            "CBFC Rx CF_Update CtlOS Spacing Min"
        ),
        "cbfc_rx_cf_update_ctl_os_spacing_error": (
            "CBFC Rx CF_Update CtlOS Spacing Error"
        ),
        "cbfc_rx_cc_update_type_1": "CBFC Rx CC_Update Type 1",
        "cbfc_rx_cc_update_type_2": "CBFC Rx CC_Update Type 2",
        "cbfc_rx_cc_update_spacing_min": "CBFC Rx CC_Update Spacing Min",
        "cbfc_rx_cc_update_spacing_min_error": (
            "CBFC Rx CC_Update Spacing Min Error"
        ),
        "cbfc_rx_cc_update_spacing_max": "CBFC Rx CC_Update Spacing Max",
        "cbfc_rx_cc_update_spacing_max_error": (
            "CBFC Rx CC_Update Spacing Max Error"
        ),
    }
    _RTT_COLUMNS = ("round_trip_time_ns", "round_trip_time_valid")

    _SENDER_VC_COLUMNS = {
        "s_p_cu": ("port", "SenderPortCreditInUse", int),
        "received_cf_update_count": ("port", "RcvCFUpdateCount", int),
        "port_excess_credit_free_error": (
            "port",
            "PortExcessCreditFreedErr",
            bool,
        ),
        "vc_status": ("vc", "VcState", str),
        "excess_credit_free_error": ("vc", "VcExcessCreditFreedErr", bool),
        "s_vc_cc": ("vc", "SVcCC", int),
        "s_vc_cf": ("vc", "SVcCF", int),
    }
    _RECEIVER_VC_COLUMNS = {
        "port_credit_limit_exceed_error": (
            "port",
            "PortCreditLimitExceededErr",
            bool,
        ),
        "vc_status": ("vc", "VcState", str),
        "drain_rate_actual": ("vc_config", "VcDrainRateActual", float),
        "credit_limit_exceed_error": ("vc", "VcCreditLimitExceededErr", bool),
        "lost_credit_err": ("vc", "VcLostCreditErr", bool),
        "r_vc_cc": ("vc", "RVcCC", int),
        "r_vc_cf": ("vc", "RVcCF", int),
    }

    def __init__(self, ixnetworkapi):
        self._api = ixnetworkapi
        self.logger = get_ixnet_logger(__name__)
        self._reset_state()

    def _reset_state(self):
        # port name -> UltraEthernet instance
        self._ue_ports = {}
        # instance name -> list of port names
        self._instances = {}
        # port name -> set of configured model impairment names
        self.configured_impairments = {}

    # ------------------------------------------------------------------
    # set_config
    # ------------------------------------------------------------------
    def config(self):
        """Push config.ultra_ethernet onto /vport/ultraEthernet.
        Must run after vport.config() and before traffic_item.config()
        because IxNetwork matches streams to CBFC VCs when traffic is applied.
        """
        previous_ue_ports = set(self._ue_ports.keys())
        self._reset_state()
        config = self._api.snappi_config
        ue_list = list(config.get("ultra_ethernet") or [])
        port_names = [p.name for p in config.ports]
        self._validate(config, ue_list, port_names)
        for inst in ue_list:
            self._instances[inst.name] = list(inst.port_names)
            for port_name in inst.port_names:
                self._ue_ports[port_name] = inst
        if not self._ue_ports and not previous_ue_ports:
            return
        with Timer(self._api, "Ultra Ethernet configuration"):
            vports = self._api.select_vports()
            if self._ue_ports:
                # set_config replaces the config: impairments started under
                # the previous one must not keep running
                regex = "^(%s)$" % "|".join(
                    re.escape(p) for p in self._ue_ports
                )
                self._api._vport.find(Name=regex).StopAllUeImpairment()
            imports = []
            vc_imports = []
            llr_reinit = []
            cbfc_enable = []
            for port_name, inst in self._ue_ports.items():
                vport = vports[port_name]
                ue_xpath = "%s/ultraEthernet" % vport["xpath"]
                # LLR INIT (and the RTT measurement) only runs when LLR is
                # enabled, so disable it first to re-run INIT on reused ports
                llr_reinit.append(
                    {
                        "xpath": "%s/linkLayerRetry" % ue_xpath,
                        "localEnable": False,
                        "remoteEnable": False,
                    }
                )
                # changing VCs on a live CBFC pair can leave the sender in
                # Error (lost credits); keep CBFC off until VCs are applied
                for node in ("cbfcSender", "cbfcReceiver"):
                    llr_reinit.append(
                        {"xpath": "%s/%s" % (ue_xpath, node), "enable": False}
                    )
                imports.append(self._phy_import(ue_xpath, inst.phy))
                imports.append(self._llr_import(ue_xpath, inst.llr))
                imports.extend(
                    self._impairment_imports(
                        port_name, ue_xpath, inst.get("impairment")
                    )
                )
                cbfc = inst.get("cbfc")
                sender = cbfc.get("sender") if cbfc is not None else None
                receiver = cbfc.get("receiver") if cbfc is not None else None
                imports.append(self._l1_cbfc_import(vport, sender, receiver))
                imports.append(
                    self._cbfc_import(ue_xpath, "cbfcSender", sender, True)
                )
                imports.append(
                    self._cbfc_import(
                        ue_xpath, "cbfcReceiver", receiver, False
                    )
                )
                vc_imports.extend(
                    self._vc_imports(ue_xpath, "cbfcSender", sender)
                )
                vc_imports.extend(
                    self._vc_imports(ue_xpath, "cbfcReceiver", receiver)
                )
                for node, direction in (
                    ("cbfcReceiver", receiver),
                    ("cbfcSender", sender),
                ):
                    if direction is not None:
                        cbfc_enable.append(
                            {
                                "xpath": "%s/%s" % (ue_xpath, node),
                                "enable": True,
                            }
                        )
            self._import(llr_reinit)
            self._import(imports)
            # IxNetwork counts a VC against the 4-lossless limit even when it
            # is re-committed as lossless, and vcCount creates new VCs as
            # lossless; reset every VC to best effort first so the lossless
            # count only ever grows up to the configured (validated) number
            # mappings are cleared too: a value may only belong to one VC, so
            # writing the new mappings one VC at a time could collide with a
            # value still held by another VC from the previous config
            self._import(
                [
                    {
                        "xpath": vc["xpath"],
                        "vcMode": "bestEffort",
                        "vcVlanPcpMappingDEI0": "",
                        "vcVlanPcpMappingDEI1": "",
                        "vcDscpMapping": "",
                        "esunCos": "",
                    }
                    for vc in vc_imports
                ]
            )
            self._import(vc_imports)
            # receivers first so they can grant credits once senders start
            cbfc_enable.sort(key=lambda i: i["xpath"].endswith("cbfcSender"))
            self._import(cbfc_enable)
            stale = [
                p
                for p in previous_ue_ports
                if p in vports and p not in self._ue_ports
            ]
            self._reset_ue_ports(vports, stale)
            if self._ue_ports:
                self._enable_stat_view(wait=False)

    def _find_stat_view(self):
        return self._api._ixnetwork.Statistics.View.find(
            Caption="^%s$" % re.escape(self._LLR_CBFC_VIEW)
        )

    def _enable_stat_view(self, wait=True, timeout=60):
        """The UEC stat view ships with data collection disabled; enable it
        (same as the GUI's enable data collection) and wait for rows.
        """
        view = self._find_stat_view()
        if len(view) == 0:
            raise SnappiIxnException(
                500, "%s view is not available" % self._LLR_CBFC_VIEW
            )
        if not view.Enabled:
            view.Enabled = True
        if not wait:
            return
        start = time.time()
        while True:
            # RESTpy caches the Data child, so re-select on every poll
            data = self._find_stat_view().Data
            if data.IsReady and data.RowCount > 0:
                return
            if time.time() - start > timeout:
                raise SnappiIxnException(
                    500,
                    "%s view has no data after %d seconds"
                    % (self._LLR_CBFC_VIEW, timeout),
                )
            time.sleep(1)

    def _import(self, imports):
        """Errata on UE nodes mean the setting was not committed (e.g. port
        hardware without UE support), so fail instead of only warning.
        """
        if len(imports) == 0:
            return
        errata = self._api._ixnetwork.ResourceManager.ImportConfig(
            json.dumps(imports), False
        )
        if errata:
            raise SnappiIxnException(
                400, ["Ultra Ethernet configuration failed:"] + list(errata)
            )

    def _phy_import(self, ue_xpath, phy):
        tx = phy.tx_control_ordered_set
        rx = phy.rx_control_ordered_set
        phy_import = {
            "xpath": "%s/phy" % ue_xpath,
            "oCode": "0x%X" % phy.o_code,
            "txCtlOSMinSpacing": tx.min_spacing,
            "txCtlOSMinSpacingStartPkt": tx.min_spacing_at_frame_start,
            "txCtlOSMinSpacingWithinPkt": tx.min_spacing_within_frame,
            "llrCtlOSTargetSpacing": tx.llr_target_spacing,
            "cfMinTimerBytes": tx.cbfc_cf_min_timer,
            "cfMaxTimerBytes": tx.cbfc_cf_max_timer,
        }
        # rx checks have no default: set means enabled, unset means disabled
        for field, (enable_attr, value_attr) in self._PHY_RX_CHECKS.items():
            value = rx.get(field)
            phy_import[enable_attr] = value is not None
            if value is not None:
                phy_import[value_attr] = value
        return phy_import

    def _llr_import(self, ue_xpath, llr):
        init_data = llr.init_data
        llr_import = {
            "xpath": "%s/linkLayerRetry" % ue_xpath,
            "localEnable": llr.local_enable,
            "remoteEnable": llr.remote_enable,
            "outstandingSeqMax": llr.outstanding_seq_max,
            "outstandingDataMax": llr.outstanding_data_max,
            "replayTimerMax": llr.replay_timer_max,
            "replayCtMax": llr.replay_count_max,
            "pcsLostStatusTimerMax": llr.pcs_lost_status_timer_max,
            "dataAgeTimerMax": llr.data_age_timer_max,
            "llrInitBehavior": self._LLR_BEHAVIOR[llr.init_behavior],
            "llrFlushBehavior": self._LLR_BEHAVIOR[llr.flush_behavior],
            "reInitOnDiscard": llr.re_init_on_discard,
            # round_trip_time_* is only measured with timestamp INIT data
            "initDataIsTimeStamp": init_data.choice == "timestamp",
            "initialSequence": self._hex_bytes(llr.initial_sequence, 3),
            "replayedFrameTimestampMode": llr.replayed_frame_timestamp,
        }
        if init_data.choice == "value":
            llr_import["initData"] = self._hex_bytes(init_data.value, 2)
        return llr_import

    @staticmethod
    def _hex_bytes(value, length):
        """IxNetwork takes LLR INIT fields as space separated hex bytes"""
        data = value.to_bytes(length, "big")
        return " ".join("%02X" % b for b in data)

    def _impairment_imports(self, port_name, ue_xpath, impairment):
        configured = set()
        imports = []
        if impairment is not None:
            for name, (_, ixn_name, attrs) in self._IMPAIRMENTS.items():
                imp = impairment.get(name)
                if imp is None:
                    continue
                configured.add(name)
                imp_import = {
                    "xpath": "%s/impairment/%s" % (ue_xpath, ixn_name)
                }
                for field, ixn_attr in attrs.items():
                    imp_import[ixn_attr] = getattr(imp, field)
                imports.append(imp_import)
        self.configured_impairments[port_name] = configured
        return imports

    def _l1_cbfc_import(self, vport, sender, receiver):
        return {
            "xpath": "%s/l1Config/%s"
            % (vport["xpath"], vport["type"].replace("Fcoe", "")),
            "enableCreditBasedFlowControl": sender is not None
            or receiver is not None,
        }

    def _cbfc_import(self, ue_xpath, node, direction, is_sender):
        cbfc_import = {"xpath": "%s/%s" % (ue_xpath, node)}
        if direction is None:
            cbfc_import["enable"] = False
            cbfc_import["vcCount"] = 0
            return cbfc_import
        vcs = list(direction.virtual_channels)
        credit_limit = direction.credit_limit
        cbfc_import.update(
            {
                "vcCount": len(vcs),
                "creditMode": self._CREDIT_MODE[credit_limit.choice],
                "cellSize": str(direction.credit_size),
                "pktOverhead": direction.packet_overhead,
                "protocol": self._MAPPING_TO_PROTOCOLS[direction.mapping],
                "priority": self._PRIORITY[direction.priority],
            }
        )
        if credit_limit.choice == "per_port":
            cbfc_import["totalCredit"] = credit_limit.per_port.total_credits
        if "esun_cos" in self._MAPPING_TO_CLASSIFIERS[direction.mapping]:
            cbfc_import["esunEtherType"] = "0x%04X" % direction.esun_ether_type
        cc = direction.cc_message
        if is_sender:
            type1, type2 = self._cc_generation(cc.generation, vcs)
            cbfc_import.update(
                {
                    "enableCCType1Msg": type1,
                    "enableCCType2Msg": type2,
                    "ccMsgTimer": cc.timer,
                    "ccCID": cc.company_id.upper(),
                    "ccSrcMACAddress": cc.source_address.upper(),
                    "ccDestMACAddress": cc.destination_address.upper(),
                    "llrEligible": cc.llr_eligible,
                }
            )
        else:
            cbfc_import["expectedccCID"] = cc.expected_company_id.upper()
            for field, enable_attr, value_attr in (
                ("cc_min_spacing", "enableCCMinSpacing", "ccMinSpacing"),
                ("cc_max_spacing", "enableCCMaxSpacing", "ccMaxSpacing"),
            ):
                value = cc.get(field)
                cbfc_import[enable_attr] = value is not None
                if value is not None:
                    cbfc_import[value_attr] = value
        return cbfc_import

    def _cc_generation(self, generation, vcs):
        if generation == "vc_0_15":
            return True, False
        if generation == "vc_16_31":
            return False, True
        if generation == "all":
            return True, True
        if generation == "none":
            return False, False
        lossless = [i for i, vc in enumerate(vcs) if vc.choice == "lossless"]
        return (
            any(i <= 15 for i in lossless),
            any(i >= 16 for i in lossless),
        )

    def _vc_imports(self, ue_xpath, node, direction):
        if direction is None:
            return []
        per_vc = direction.credit_limit.choice == "per_vc"
        imports = []
        for index, vc in enumerate(direction.virtual_channels):
            mapping = vc.get("mapping")
            vlan = mapping.get("vlan_pcp_dei") if mapping else None
            dscp = None
            if mapping is not None:
                dscp = mapping.get("ipv4_dscp") or mapping.get("ipv6_dscp")
            esun = mapping.get("esun_cos") if mapping else None
            vc_import = {
                "xpath": "%s/%s/vc[%d]" % (ue_xpath, node, index + 1),
                "vcMode": self._VC_MODE[vc.choice],
                "vcVlanPcpMappingDEI0": self._join(
                    vlan.get("pcp_dei0") if vlan else None
                ),
                "vcVlanPcpMappingDEI1": self._join(
                    vlan.get("pcp_dei1") if vlan else None
                ),
                "vcDscpMapping": self._join(
                    dscp.get("values") if dscp else None
                ),
                "esunCos": self._join(esun.get("values") if esun else None),
            }
            if per_vc and vc.choice == "lossless":
                vc_import["vcCreditLimit"] = vc.lossless.credit_limit
            if node == "cbfcReceiver" and vc.choice == "lossless":
                # unset means the receiver frees buffers as fast as it
                # receives; IxNetwork's own default is 20% of line rate
                drain_rate = vc.lossless.get("drain_rate")
                vc_import["vcDrainRate"] = (
                    100 if drain_rate is None else drain_rate
                )
            imports.append(vc_import)
        return imports

    @staticmethod
    def _join(values):
        if not values:
            return ""
        return ",".join(str(v) for v in values)

    def _reset_ue_ports(self, vports, port_names):
        """Vports are reused across set_config calls: disable LLR/CBFC and
        stop impairments on ports that used UE before but no longer do.
        """
        if len(port_names) == 0:
            return
        imports = []
        for port_name in port_names:
            self.logger.debug("Resetting Ultra Ethernet on %s" % port_name)
            ue_xpath = "%s/ultraEthernet" % vports[port_name]["xpath"]
            imports.extend(
                [
                    {
                        "xpath": "%s/linkLayerRetry" % ue_xpath,
                        "localEnable": False,
                        "remoteEnable": False,
                    },
                    {"xpath": "%s/cbfcSender" % ue_xpath, "enable": False},
                    {"xpath": "%s/cbfcReceiver" % ue_xpath, "enable": False},
                    self._l1_cbfc_import(vports[port_name], None, None),
                ]
            )
        self._import(imports)
        regex = "^(%s)$" % "|".join(re.escape(p) for p in port_names)
        self._api._vport.find(Name=regex).StopAllUeImpairment()

    # ------------------------------------------------------------------
    # validation
    # ------------------------------------------------------------------
    def _validate(self, config, ue_list, port_names):
        errors = []
        seen = {}
        for inst in ue_list:
            for port_name in inst.port_names:
                if port_name not in port_names:
                    errors.append(
                        "ultra_ethernet %s: port %s is not in config.ports"
                        % (inst.name, port_name)
                    )
                if port_name in seen:
                    errors.append(
                        "port %s is used by ultra_ethernet %s and %s"
                        % (port_name, seen[port_name], inst.name)
                    )
                seen[port_name] = inst.name
            cbfc = inst.get("cbfc")
            if cbfc is None:
                continue
            for direction_name in ("sender", "receiver"):
                direction = cbfc.get(direction_name)
                if direction is not None:
                    errors.extend(
                        self._validate_cbfc(
                            "ultra_ethernet %s cbfc.%s"
                            % (inst.name, direction_name),
                            direction,
                            direction_name == "receiver",
                        )
                    )
            if (
                cbfc.get("sender") is not None
                or cbfc.get("receiver") is not None
            ):
                errors.extend(self._validate_no_pause(config, inst))
        if errors:
            raise SnappiIxnException(400, errors)

    def _validate_cbfc(self, prefix, direction, is_receiver):
        errors = []
        if direction.credit_size not in self._CELL_SIZES:
            errors.append(
                "%s: credit_size %s is not one of %s"
                % (prefix, direction.credit_size, list(self._CELL_SIZES))
            )
        classifiers = self._MAPPING_TO_CLASSIFIERS[direction.mapping]
        if direction.priority not in classifiers:
            errors.append(
                "%s: priority %s is not enabled by mapping %s"
                % (prefix, direction.priority, direction.mapping)
            )
        if "esun_cos" in classifiers and (
            direction.esun_ether_type in self._RESERVED_ETHER_TYPES
        ):
            errors.append(
                "%s: esun_ether_type 0x%04X is reserved"
                % (prefix, direction.esun_ether_type)
            )
        vcs = list(direction.virtual_channels)
        if len(vcs) == 0:
            errors.append(
                "%s: at least one virtual channel is required" % prefix
            )
        if len(vcs) > self._MAX_VCS:
            errors.append(
                "%s: at most %d virtual channels are supported"
                % (prefix, self._MAX_VCS)
            )
        lossless = [vc for vc in vcs if vc.choice == "lossless"]
        if len(lossless) > self._MAX_LOSSLESS_VCS:
            errors.append(
                "%s: at most %d lossless VCs are supported"
                % (prefix, self._MAX_LOSSLESS_VCS)
            )
        used = {}
        for index, vc in enumerate(vcs):
            mapping = vc.get("mapping")
            values = {}
            if mapping is not None:
                vlan = mapping.get("vlan_pcp_dei")
                if vlan is not None:
                    values["vlan_pcp_dei"] = [
                        ("dei0", v) for v in vlan.get("pcp_dei0") or []
                    ] + [("dei1", v) for v in vlan.get("pcp_dei1") or []]
                for name in ("ipv4_dscp", "ipv6_dscp", "esun_cos"):
                    obj = mapping.get(name)
                    if obj is not None:
                        values[name] = obj.get("values") or []
            for name, keys in values.items():
                if name not in classifiers:
                    errors.append(
                        "%s: virtual_channels[%d] maps %s which mapping %s "
                        "does not enable"
                        % (prefix, index, name, direction.mapping)
                    )
                    continue
                for key in keys:
                    owner = used.setdefault((name, key), index)
                    if owner != index:
                        errors.append(
                            "%s: %s value %s is mapped to virtual_channels "
                            "%d and %d" % (prefix, name, key, owner, index)
                        )
            if vc.choice == "lossless" and not any(values.values()):
                self._api.warning(
                    "%s: lossless virtual_channels[%d] has no mapping and "
                    "will not receive traffic" % (prefix, index)
                )
        if is_receiver:
            cc = direction.cc_message
            cc_min, cc_max = cc.get("cc_min_spacing"), cc.get("cc_max_spacing")
            if cc_min is not None and cc_max is not None and cc_min > cc_max:
                errors.append(
                    "%s: cc_min_spacing %d is greater than cc_max_spacing %d"
                    % (prefix, cc_min, cc_max)
                )
        return errors

    def _validate_no_pause(self, config, inst):
        errors = []
        for layer1 in config.get("layer1") or []:
            flow_control = layer1.get("flow_control")
            if flow_control is None or flow_control.choice != "ieee_802_3x":
                continue
            for port_name in set(layer1.port_names) & set(inst.port_names):
                errors.append(
                    "port %s: CBFC cannot be combined with IEEE 802.3x PAUSE"
                    % port_name
                )
        return errors

    # ------------------------------------------------------------------
    # flows
    # ------------------------------------------------------------------
    def configure_flow(self, ce_dict, flow):
        """Transform flow.ultra_ethernet to configElement/ue and bind flows
        sent from a CBFC sender port to a VC.
        """
        ue = {}
        flow_ue = flow.get("ultra_ethernet")
        if flow_ue is not None:
            ue["llrEligible"] = flow_ue.llr_eligible
        # cbfc_vc only takes effect on a CBFC sender port; IxNetwork defaults
        # to "none" (outside CBFC accounting) while the model defaults to auto
        sender_ports = self._flow_tx_ports(flow) & self._sender_ports()
        if sender_ports:
            cbfc_vc = flow_ue.get("cbfc_vc") if flow_ue is not None else None
            choice = cbfc_vc.choice if cbfc_vc is not None else "auto"
            ue["cbfcVcAssignmentMode"] = choice
            if choice == "manual":
                vc_id = cbfc_vc.manual.vc_id
                for port_name in sender_ports:
                    sender = self._ue_ports[port_name].cbfc.sender
                    if vc_id >= len(sender.virtual_channels):
                        raise SnappiIxnException(
                            400,
                            "flow %s: cbfc_vc.manual.vc_id %d is not a "
                            "virtual channel of the CBFC sender on port %s"
                            % (flow.name, vc_id, port_name),
                        )
                ue["cbfcManualVcId"] = str(vc_id)
        if not ue:
            return
        for ce in ce_dict:
            ce["ue"] = dict(ue, xpath="%s/ue" % ce["xpath"])

    def _sender_ports(self):
        return {
            port_name
            for port_name, inst in self._ue_ports.items()
            if inst.get("cbfc") is not None
            and inst.cbfc.get("sender") is not None
        }

    def _flow_tx_ports(self, flow):
        tx_rx = flow.tx_rx
        if tx_rx.choice == "port":
            return {tx_rx.port.tx_name}
        tx_names = set(tx_rx.device.tx_names or [])
        ports = set()
        for device in self._api.snappi_config.devices:
            for eth in device.ethernets:
                names = {eth.name}
                names.update(ip.name for ip in eth.ipv4_addresses)
                names.update(ip.name for ip in eth.ipv6_addresses)
                if tx_names & names and eth.connection.choice == "port_name":
                    ports.add(eth.connection.port_name)
        return ports

    # ------------------------------------------------------------------
    # set_control_state
    # ------------------------------------------------------------------
    def set_state(self, payload):
        choice = payload.choice
        if choice == "llr":
            self._set_llr_state(payload.llr)
        elif choice == "cbfc":
            self._set_cbfc_state(payload.cbfc)
        elif choice == "impairment":
            self._set_impairment_state(payload.impairment)
        else:
            raise SnappiIxnException(
                400,
                "%s is not a supported ultra_ethernet control choice" % choice,
            )

    def _instance_ports(self, names):
        names = names or list(self._instances.keys())
        ports = []
        for name in names:
            if name not in self._instances:
                raise SnappiIxnException(
                    400, "ultra_ethernet %s is not configured" % name
                )
            ports.extend(p for p in self._instances[name] if p not in ports)
        return ports

    def _set_llr_state(self, llr):
        attrs = self._LLR_STATE[llr.state]
        with Timer(self._api, "Ultra Ethernet LLR %s" % llr.state):
            for port_name in self._instance_ports(llr.ultra_ethernet_names):
                self._find_ue(port_name, True).LinkLayerRetry.update(**attrs)

    def _set_cbfc_state(self, cbfc):
        sender_state, receiver_state = self._CBFC_STATE[cbfc.state]
        ports = self._instance_ports(cbfc.ultra_ethernet_names)
        # enable_all / disable_all act on the configured directions only;
        # explicitly enabling a direction that is not configured is an error
        acts_on_all = cbfc.state in ("enable_all", "disable_all")
        targets = []
        for port_name in ports:
            inst_cbfc = self._ue_ports[port_name].get("cbfc")
            states = {}
            for state, direction in (
                (sender_state, "sender"),
                (receiver_state, "receiver"),
            ):
                configured = (
                    inst_cbfc is not None
                    and inst_cbfc.get(direction) is not None
                )
                if state is True and not configured and not acts_on_all:
                    raise SnappiIxnException(
                        400,
                        "cbfc %s is not configured on port %s"
                        % (direction, port_name),
                    )
                if state is not None and (configured or not acts_on_all):
                    states[direction] = state
            targets.append((port_name, states))
        if cbfc.state == "clear_receiver_errors":
            receiver_ports = [
                p
                for p in ports
                if self._ue_ports[p].get("cbfc") is not None
                and self._ue_ports[p].cbfc.get("receiver") is not None
            ]
            if receiver_ports:
                regex = "^(%s)$" % "|".join(
                    re.escape(p) for p in receiver_ports
                )
                with Timer(self._api, "Ultra Ethernet CBFC clear errors"):
                    self._api._vport.find(
                        Name=regex
                    ).ClearCbfcReceiverCLError()
            return
        with Timer(self._api, "Ultra Ethernet CBFC %s" % cbfc.state):
            for port_name, states in targets:
                ue = self._find_ue(port_name, True)
                if "sender" in states:
                    ue.CbfcSender.update(Enable=states["sender"])
                if "receiver" in states:
                    ue.CbfcReceiver.update(Enable=states["receiver"])

    def _set_impairment_state(self, impairment):
        name = impairment.impairment
        state = impairment.state
        ixn_enum = self._IMPAIRMENTS[name][1]
        if state in ("start_all", "stop_all"):
            ports = list(self._ue_ports.keys())
        else:
            ports = list(impairment.port_names or [])
            if len(ports) == 0:
                raise SnappiIxnException(
                    400, "port_names is required for impairment %s" % state
                )
            for port_name in ports:
                if port_name not in self._ue_ports:
                    raise SnappiIxnException(
                        400,
                        "ultra_ethernet is not configured on port %s"
                        % port_name,
                    )
        if state.startswith("start"):
            for port_name in ports:
                if name not in self.configured_impairments.get(port_name, ()):
                    raise SnappiIxnException(
                        400,
                        "impairment %s is not configured on port %s"
                        % (name, port_name),
                    )
        if len(ports) == 0:
            return
        regex = "^(%s)$" % "|".join(re.escape(p) for p in ports)
        vports = self._api._vport.find(Name=regex)
        with Timer(self._api, "Ultra Ethernet impairment %s" % state):
            if state.startswith("start"):
                vports.StartUeImpairment(Arg2=ixn_enum)
            else:
                vports.StopUeImpairment(Arg2=ixn_enum)

    # ------------------------------------------------------------------
    # get_metrics
    # ------------------------------------------------------------------
    def results(self, request):
        choice = request.choice
        ports = list(request.port_names or self._ue_ports.keys())
        for port_name in ports:
            if port_name not in self._ue_ports:
                raise SnappiIxnException(
                    400,
                    "ultra_ethernet is not configured on port %s" % port_name,
                )
        columns = list(getattr(request, choice).column_names or [])
        with Timer(self._api, "Ultra Ethernet %s" % choice):
            if choice == "llr_cbfc_stat":
                return self._llr_cbfc_results(ports, columns)
            if choice == "sender_vc_stat":
                return self._vc_results(ports, columns, "sender")
            if choice == "receiver_vc_stat":
                return self._vc_results(ports, columns, "receiver")
            if choice == "impairment_stat":
                return self._impairment_results(ports)
        raise SnappiIxnException(
            400, "%s is not a supported ultra_ethernet metric choice" % choice
        )

    def _llr_cbfc_results(self, ports, columns):
        columns = columns or (
            list(self._LLR_CBFC_COLUMNS.keys()) + list(self._RTT_COLUMNS)
        )
        rows = {p: {"port_name": p} for p in ports}
        view_columns = [c for c in columns if c in self._LLR_CBFC_COLUMNS]
        if view_columns:
            self._enable_stat_view()
            table = self._api.assistant.StatViewAssistant(self._LLR_CBFC_VIEW)
            for row in table.Rows:
                port_name = row["Port Name"]
                if port_name not in rows:
                    continue
                for column in view_columns:
                    value = self._stat_value(
                        column, row[self._LLR_CBFC_COLUMNS[column]]
                    )
                    if value is not None:
                        rows[port_name][column] = value
        if any(c in self._RTT_COLUMNS for c in columns):
            for port_name in ports:
                llr = self._find_ue(port_name, True).LinkLayerRetry
                # InitRttNs reads "N/A" until LLR init completes
                # IxNetwork reports fractional ns (e.g. "802.5")
                rtt = self._state_value(llr.InitRttNs, float)
                if "round_trip_time_ns" in columns and rtt is not None:
                    rows[port_name]["round_trip_time_ns"] = rtt
                if "round_trip_time_valid" in columns:
                    rows[port_name]["round_trip_time_valid"] = bool(
                        self._state_value(llr.InitRttIsValid, bool)
                    )
        return [{"choice": "llr_cbfc", "llr_cbfc": rows[p]} for p in ports]

    def _stat_value(self, column, value):
        if value is None:
            return None
        value = str(value).strip()
        if value == "" or value.upper() == "N/A":
            return None
        if column in self._ENUM_COLUMNS:
            return self._enum_value(column, value)
        if column == "mean_time_between_phy_errors":
            return float(value)
        return int(float(value))

    def _enum_value(self, column, value):
        allowed = snappi.UltraEthernetLlrCbfcMetric._TYPES[column]["enum"]
        value = re.sub(r"[\s/-]+", "_", value.lower())
        # e.g. "LLR Transmit State" reports "LLR_OFF" for off
        if value not in allowed and value.startswith("llr_"):
            value = value[len("llr_") :]
        if value not in allowed:
            self._api.warning(
                "unexpected %s value %s; supported values are %s"
                % (column, value, allowed)
            )
            return None
        return value

    def _vc_results(self, ports, columns, direction):
        if direction == "sender":
            column_map, node, choice = (
                self._SENDER_VC_COLUMNS,
                "CbfcSender",
                "sender_vc",
            )
        else:
            column_map, node, choice = (
                self._RECEIVER_VC_COLUMNS,
                "CbfcReceiver",
                "receiver_vc",
            )
        columns = columns or list(column_map.keys())
        results = []
        for port_name in ports:
            cbfc = self._ue_ports[port_name].get("cbfc")
            if cbfc is None or cbfc.get(direction) is None:
                continue
            model_vcs = list(cbfc.get(direction).virtual_channels)
            ixn_direction = getattr(self._find_ue(port_name, True), node)
            port_state = ixn_direction.State
            for vc in ixn_direction.Vc.find():
                row = {"port_name": port_name, "vc_id": vc.VcId}
                sources = {"port": port_state, "vc": vc.State, "vc_config": vc}
                for column in columns:
                    if (
                        column == "drain_rate_actual"
                        and not self._has_drain_rate(model_vcs, vc.VcId)
                    ):
                        continue
                    level, attr, cast = column_map[column]
                    value = self._state_value(
                        getattr(sources[level], attr), cast
                    )
                    if value is None:
                        continue
                    row[column] = value
                results.append({"choice": choice, choice: row})
        return results

    @staticmethod
    def _has_drain_rate(model_vcs, vc_id):
        if vc_id >= len(model_vcs) or model_vcs[vc_id].choice != "lossless":
            return False
        return model_vcs[vc_id].lossless.get("drain_rate") is not None

    @staticmethod
    def _state_value(value, cast):
        if value is None:
            return None
        if isinstance(value, str):
            value = value.strip()
            if value == "" or value.upper() == "N/A":
                return None
            if cast is bool:
                return value.lower() in ("yes", "true")
        return value if cast is None else cast(value)

    def _impairment_results(self, ports):
        results = []
        for port_name in ports:
            impairment = self._find_ue(port_name, True).Impairment
            for name in self._IMPAIRMENTS:
                if name not in self.configured_impairments.get(port_name, ()):
                    continue
                child = getattr(impairment, self._IMPAIRMENTS[name][0])
                state = self._TEST_STATE.get(child.TestState, child.TestState)
                if state == "error":
                    self._api.warning(
                        "impairment %s on port %s: %s"
                        % (name, port_name, child.TestStatus)
                    )
                results.append(
                    {
                        "choice": "impairment",
                        "impairment": {
                            "port_name": port_name,
                            "impairment": name,
                            "state": state,
                        },
                    }
                )
        return results

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def _find_vport(self, port_name):
        return self._api._vport.find(Name="^%s$" % re.escape(port_name))

    def _find_ue(self, port_name, required=False):
        vport = self._find_vport(port_name)
        if len(vport) == 0:
            if required:
                raise SnappiIxnException(
                    400, "port %s is not configured" % port_name
                )
            return None
        return vport.UltraEthernet.find()
