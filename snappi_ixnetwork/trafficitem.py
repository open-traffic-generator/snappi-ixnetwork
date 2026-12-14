import json
import re
import snappi
from snappi_ixnetwork.timer import Timer
from snappi_ixnetwork.logger import get_ixnet_logger
from snappi_ixnetwork.exceptions import SnappiIxnException
from snappi_ixnetwork.customfield import CustomField
from snappi_ixnetwork.device.macsec import Macsec
from snappi_ixnetwork.device.lag_macsec import LagMacsec
from snappi_ixnetwork.device.rocev2 import RoCEv2


class TrafficItem(CustomField):
    """TrafficItem configuration

    Args
    ----
    - ixnetworkapi (Api): instance of the ixnetworkapi class
    """

    _RESULT_COLUMNS = [
        ("frames_tx", "Tx Frames", int),
        ("frames_rx", "Rx Frames", int),
        ("frames_tx_rate", "Tx Frame Rate", float),
        ("frames_rx_rate", "Rx Frame Rate", float),
        ("bytes_tx", "Tx Bytes", int),
        ("bytes_rx", "Rx Bytes", int),
        ("loss", "Loss %", float),
        ("tx_l1_rate_bps", "Tx L1 Rate (bps)", float),
        ("rx_l1_rate_bps", "Rx L1 Rate (bps)", float),
        ("tx_rate_bytes", "Tx Rate (Bps)", float),
        ("rx_rate_bytes", "Rx Rate (Bps)", float),
        ("tx_rate_bps", "Tx Rate (bps)", float),
        ("rx_rate_bps", "Rx Rate (bps)", float),
        ("tx_rate_kbps", "Tx Rate (Kbps)", float),
        ("rx_rate_kbps", "Rx Rate (Kbps)", float),
        ("tx_rate_mbps", "Tx Rate (Mbps)", float),
        ("rx_rate_mbps", "Rx Rate (Mbps)", float),
    ]

    _RESULT_LATENCY_STORE_FORWARD = [
        ("minimum_ns", "Store-Forward Min Latency (ns)", int),
        ("maximum_ns", "Store-Forward Max Latency (ns)", int),
        ("average_ns", "Store-Forward Avg Latency (ns)", int),
    ]

    _RESULT_LATENCY_CUT_THROUGH = [
        ("minimum_ns", "Cut-Through Min Latency (ns)", int),
        ("maximum_ns", "Cut-Through Max Latency (ns)", int),
        ("average_ns", "Cut-Through Avg Latency (ns)", int),
    ]

    _RESULT_TIMESTAMP = [
        ("first_timestamp_ns", "First TimeStamp", int),
        ("last_timestamp_ns", "Last TimeStamp", int),
    ]

    _RESULT_ROCEV2_COLUMNS = [
        ("port_tx", "Tx Port", str),
        ("port_rx", "Rx Port", str),
        ("src_qp", "Src QP", int),
        ("dest_qp", "Dest QP", int),
        ("src_ipv4", "Src IPv4", str),
        ("dest_ipv4", "Dest IPv4", str),
        ("data_frames_tx", "Frames Tx", int),
        ("data_frames_rx", "Frames Rx", int),
        ("frame_delta", "Frames Delta", int),
        ("data_frames_retransmitted", "Frames ReTx", int),
        ("tx_bytes", "Bytes Tx", int),
        ("rx_bytes", "Bytes Rx", int),
        ("data_tx_rate", "Rate Tx (Gbps)", float),
        ("data_rx_rate", "Rate Rx (Gbps)", float),
        ("message_tx", "Messages Tx", int),
        ("message_complete_rx", "Messages Rx", int),
        ("message_fail", "Messages Failed", int),
        ("flow_completion_time", "FCT (ms)", int),
        ("avg_latency", "Avg Latency (ns)", int),
        ("min_latency", "Min Latency (ns)", int),
        ("max_latency", "Max Latency (ns)", int),
        ("ecn_ce_rx", "ECN-CE Rx", int),
        ("cnp_tx", "CNP Tx", int),
        ("cnp_rx", "CNP Rx", int),
        ("ack_tx", "ACK Tx", int),
        ("ack_rx", "ACK Rx", int),
        ("nak_tx", "NAK Tx", int),
        ("nak_rx", "NAK Rx", int),
        ("frame_sequence_error", "Frames SeqError", int),
        ("first_timestamp", "First TimeStamp", str),
        ("last_timestamp", "Last TimeStamp", str),
    ]

    _STACK_IGNORE = ["ethernet.fcs", "pfcPause.fcs"]

    _TYPE_TO_HEADER = {
        "ethernet": "ethernet",
        "pfcPause": "pfcpause",
        "vlan": "vlan",
        "ipv4": "ipv4",
        "ipv6": "ipv6",
        "tcp": "tcp",
        "udp": "udp",
        "gtpu": "gtpv1",
        "gTPuOptionalFields": "gtpv1option",
        "custom": "custom",
        "vxlan": "vxlan",
        "ethernetARP": "arp",
        "macsec": "macsec",
        # added by IxNetwork for flows over a hardware MACsec SecY, there is
        # no snappi header for it
        "MacsecHw": "MacsecHw",
        "payloadProtocolType": "payloadProtocolType",
        "icmpv2": "icmp",
        "icmpv6": "icmpv6",
        "mpls": "mpls",
        "ipv6RoutingType4": "ipv6_extension_header",
        "ipv6GSRHType4": "ipv6_extension_header",
    }

    _HEADER_TO_TYPE = {
        "ethernet": "ethernet",
        "pfcpause": "pfcPause",
        "ethernetpause": "ethernet",
        "ethernetpauseUHD": "globalPause",
        "vlan": "vlan",
        "ipv4": "ipv4",
        "ipv6": "ipv6",
        "tcp": "tcp",
        "udp": "udp",
        "gtpv1": "gtpu",
        "gtpv1option": "gTPuOptionalFields",
        "custom": "custom",
        "vxlan": "vxlan",
        "arp": "ethernetARP",
        "macsec": "macsec",
        "MacsecHw": "MacsecHw",
        "payloadProtocolType": "payloadProtocolType",
        "icmp": "icmpv2",
        "icmpv6": "icmpv6",
        "mpls": "mpls",
        "ipv6_extension_header": "ipv6RoutingType4",
    }

    _ETHERNETPAUSEUHD = {
        "dst": "globalPause.header.header.dstAddress",
        "src": "globalPause.header.header.srcAddress",
        "ether_type": "globalPause.header.header.ethertype",
        "control_op_code": "globalPause.header.macControl.controlOpcode",
        "time": "globalPause.header.macControl.pfcQueue0",
        "order": ["dst", "src", "ether_type", "control_op_code", "time"],
        "convert_int_to_hex": ["ether_type", "time"],
    }

    _BIT_RATE_UNITS_TYPE = {
        "bps": "bitsPerSec",
        "kbps": "kbitsPerSec",
        "mbps": "mbitsPerSec",
        "gbps": "mbytesPerSec",
    }

    _LATENCY = {"cut_through": "cutThrough", "store_forward": "storeForward"}

    _PFCPAUSE = {
        "dst": "pfcPause.header.header.dstAddress",
        "src": "pfcPause.header.header.srcAddress",
        "ether_type": "pfcPause.header.header.ethertype",
        "control_op_code": "pfcPause.header.macControl.controlOpcode",
        "class_enable_vector": "pfcPause.header.macControl.priorityEnableVector",
        "pause_class_0": "pfcPause.header.macControl.pauseQuanta.pfcQueue0",
        "pause_class_1": "pfcPause.header.macControl.pauseQuanta.pfcQueue1",
        "pause_class_2": "pfcPause.header.macControl.pauseQuanta.pfcQueue2",
        "pause_class_3": "pfcPause.header.macControl.pauseQuanta.pfcQueue3",
        "pause_class_4": "pfcPause.header.macControl.pauseQuanta.pfcQueue4",
        "pause_class_5": "pfcPause.header.macControl.pauseQuanta.pfcQueue5",
        "pause_class_6": "pfcPause.header.macControl.pauseQuanta.pfcQueue6",
        "pause_class_7": "pfcPause.header.macControl.pauseQuanta.pfcQueue7",
        "order": [
            "dst",
            "src",
            "ether_type",
            "control_op_code",
            "class_enable_vector",
            "pause_class_0",
            "pause_class_1",
            "pause_class_2",
            "pause_class_3",
            "pause_class_4",
            "pause_class_5",
            "pause_class_6",
            "pause_class_7",
        ],
        "convert_int_to_hex": [
            "ether_type",
            "control_op_code",
            "class_enable_vector",
            "pause_class_0",
            "pause_class_1",
            "pause_class_2",
            "pause_class_3",
            "pause_class_4",
            "pause_class_5",
            "pause_class_6",
            "pause_class_7",
        ],
    }

    _ETHERNET = {
        "dst": "ethernet.header.destinationAddress",
        "src": "ethernet.header.sourceAddress",
        "ether_type": "ethernet.header.etherType",
        "pfc_queue": "ethernet.header.pfcQueue",
        "order": ["dst", "src", "ether_type", "pfc_queue"],
        "convert_int_to_hex": ["ether_type"],
        # sets to default only when traffic type is `Raw`
        "auto_to_default": ["src", "dst"],
    }

    _MACSEC = {}

    _MPLS = {
        "label": "mpls.label.value",
        "traffic_class": "mpls.label.experimental",
        "bottom_of_stack": "mpls.label.bottomOfStack",
        "time_to_live": "mpls.label.ttl",
        "order": ["label", "traffic_class", "bottom_of_stack", "time_to_live"],
    }

    _ETHERNETPAUSE = {
        "dst": "ethernet.header.destinationAddress",
        "src": "ethernet.header.sourceAddress",
        "ether_type": "ethernet.header.etherType",
        "control_op_code": CustomField._process_ethernet_pause,
        "order": ["dst", "src", "ether_type"],
        "convert_int_to_hex": ["ether_type"],
    }

    _ARP = {
        "hardware_type": "ethernetARP.header.hardwareType",
        "protocol_type": "ethernetARP.header.protocolType",
        "hardware_length": "ethernetARP.header.hardwareAddressLength",
        "protocol_length": "ethernetARP.header.protocolAddressLength",
        "operation": "ethernetARP.header.opCode",
        "sender_hardware_addr": "ethernetARP.header.srcHardwareAddress",
        "sender_protocol_addr": "ethernetARP.header.srcIP",
        "target_hardware_addr": "ethernetARP.header.dstHardwareAddress",
        "target_protocol_addr": "ethernetARP.header.dstIP",
        "order": [
            "hardware_type",
            "protocol_type",
            "hardware_length",
            "protocol_length",
            "operation",
            "sender_hardware_addr",
            "sender_protocol_addr",
            "target_hardware_addr",
            "target_protocol_addr",
        ],
        "convert_int_to_hex": [
            "hardware_type",
            "protocol_type",
            "hardware_length",
            "protocol_length",
        ],
    }

    _VLAN = {
        "id": "vlan.header.vlanTag.vlanID",
        "cfi": "vlan.header.vlanTag.cfi",
        "priority": "vlan.header.vlanTag.vlanUserPriority",
        "tpid": "vlan.header.protocolID",
        "order": ["priority", "cfi", "id", "tpid"],
        "convert_int_to_hex": ["tpid"],
    }

    _IPV4 = {
        "version": "ipv4.header.version",
        "header_length": "ipv4.header.headerLength",
        "priority": CustomField._process_ipv4_priority,
        "raw": "ipv4.header.priority.raw",
        "precedence": "ipv4.header.priority.tos.precedence",
        "delay": "ipv4.header.priority.tos.delay",
        "throughput": "ipv4.header.priority.tos.throughput",
        "reliability": "ipv4.header.priority.tos.reliability",
        "monetary": "ipv4.header.priority.tos.monetary",
        "unused": "ipv4.header.priority.tos.unused",
        "default": "ipv4.header.priority.ds.phb.defaultPHB.defaultPHB",
        "default-unused": "ipv4.header.priority.ds.phb.defaultPHB.unused",
        "phb": "ipv4.header.priority.ds.phb.classSelectorPHB.classSelectorPHB",
        "phb-unused": "ipv4.header.priority.ds.phb.classSelectorPHB.unused",
        "af": "ipv4.header.priority.ds.phb.assuredForwardingPHB.assuredForwardingPHB",
        "af-unused": "ipv4.header.priority.ds.phb.assuredForwardingPHB.unused",
        "ef": "ipv4.header.priority.ds.phb.expeditedForwardingPHB.expeditedForwardingPHB",
        "ef-unused": "ipv4.header.priority.ds.phb.expeditedForwardingPHB.unused",
        "total_length": "ipv4.header.totalLength",
        "identification": "ipv4.header.identification",
        "reserved": "ipv4.header.flags.reserved",
        "dont_fragment": "ipv4.header.flags.fragment",
        "more_fragments": "ipv4.header.flags.lastFragment",
        "fragment_offset": "ipv4.header.fragmentOffset",
        "time_to_live": "ipv4.header.ttl",
        "protocol": "ipv4.header.protocol",
        "header_checksum": "ipv4.header.checksum",
        "src": "ipv4.header.srcIp",
        "dst": "ipv4.header.dstIp",
        "order": [
            "version",
            "header_length",
            "raw",
            "precedence",
            "delay",
            "throughput",
            "reliability",
            "monetary",
            "unused",
            "default",
            "default-unused",
            "phb",
            "phb-unused",
            "af",
            "af-unused",
            "ef",
            "ef-unused",
            "total_length",
            "identification",
            "reserved",
            "dont_fragment",
            "more_fragments",
            "fragment_offset",
            "time_to_live",
            "protocol",
            "header_checksum",
            "src",
            "dst",
        ],
        "auto_to_default": ["src", "dst"],
    }

    _IPV6 = {
        "version": "ipv6.header.versionTrafficClassFlowLabel.version",
        "traffic_class": "ipv6.header.versionTrafficClassFlowLabel.trafficClass",
        "flow_label": "ipv6.header.versionTrafficClassFlowLabel.flowLabel",
        "payload_length": "ipv6.header.payloadLength",
        "next_header": "ipv6.header.nextHeader",
        "hop_limit": "ipv6.header.hopLimit",
        "src": "ipv6.header.srcIP",
        "dst": "ipv6.header.dstIP",
        "order": [
            "version",
            "traffic_class",
            "flow_label",
            "payload_length",
            "next_header",
            "hop_limit",
            "src",
            "dst",
        ],
    }

    _TCP = {
        "src_port": "tcp.header.srcPort",
        "dst_port": "tcp.header.dstPort",
        "seq_num": "tcp.header.sequenceNumber",
        "ack_num": "tcp.header.acknowledgementNumber",
        "data_offset": "tcp.header.dataOffset",
        "reserved": "tcp.header.reserved",
        "ecn_ns": "tcp.header.ecn.nsBit",
        "ecn_cwr": "tcp.header.ecn.cwrBit",
        "ecn_echo": "tcp.header.ecn.ecnEchoBit",
        "ctl_urg": "tcp.header.controlBits.urgBit",
        "ctl_ack": "tcp.header.controlBits.ackBit",
        "ctl_psh": "tcp.header.controlBits.pshBit",
        "ctl_rst": "tcp.header.controlBits.rstBit",
        "ctl_syn": "tcp.header.controlBits.synBit",
        "ctl_fin": "tcp.header.controlBits.finBit",
        "window": "tcp.header.window",
        "order": [
            "src_port",
            "dst_port",
            "seq_num",
            "ack_num",
            "data_offset",
            "reserved",
            "ecn_ns",
            "ecn_cwr",
            "ecn_echo",
            "ctl_urg",
            "ctl_ack",
            "ctl_psh",
            "ctl_rst",
            "ctl_syn",
            "ctl_fin",
            "window",
        ],
    }

    _UDP = {
        "src_port": "udp.header.srcPort",
        "dst_port": "udp.header.dstPort",
        "length": "udp.header.length",
        "checksum": "udp.header.checksum",
        "order": ["src_port", "dst_port", "length", "checksum"],
    }

    _GTPV1 = {
        # GTP header needs to be added
        "version": "gtpu.header.version",
        "protocol_type": "gtpu.header.pt",
        "reserved": "gtpu.header.reserved",
        "e_flag": "gtpu.header.e",
        "s_flag": "gtpu.header.s",
        "pn_flag": "gtpu.header.n",
        "message_type": "tpu.header.type",
        "message_length": "gtpu.header.totalLength",
        "teid": "gtpu.header.teid",
    }

    _GTPV1OPTION = {
        # GTP header needs to be added
        "squence_number": "gTPuOptionalFields.header.sequenceNumber",
        "n_pdu_number": "gTPuOptionalFields.header.npduNumber",
        "next_extension_header_type": "gTPuOptionalFields.header.nextExtHdrField",
    }

    _CUSTOM = {
        "length": "custom.header.length",
        "data": "custom.header.data",
        "bytes": CustomField._process_custom_header,
        "order": ["length", "data"],
    }

    _VXLAN = {
        "flags": "vxlan.header.flags",
        "reserved0": "vxlan.header.reserved",
        "vni": "vxlan.header.vni",
        "reserved1": "vxlan.header.reserved8",
        "order": ["flags", "reserved0", "vni", "reserved1"],
        "convert_int_to_hex": ["flags", "reserved0", "reserved1"],
    }

    _ICMP = {
        "echo": CustomField._process_icmp_echo,
        "type": "icmpv2.message.messageType",
        "code": "icmpv2.message.codeValue",
        "checksum": "icmpv2.message.icmpChecksum",
        "identifier": "icmpv2.message.identifier",
        "sequence_number": "icmpv2.message.sequenceNumber",
        "order": ["type", "code", "checksum", "identifier", "sequence_number"],
    }

    _ICMPV6 = {
        "echo": CustomField._process_icmpv6_echo,
        "type": "icmpv6.icmpv6Message.icmpv6MessegeType.echoRequestMessage.messageType-17",
        "code": "icmpv6.icmpv6Message.icmpv6MessegeType.echoRequestMessage.code-18",
        "identifier": "icmpv6.icmpv6Message.icmpv6MessegeType.echoRequestMessage.identifier-20",
        "sequence_number": "icmpv6.icmpv6Message.icmpv6MessegeType.echoRequestMessage.sequenceNumber-21",
        "checksum": "icmpv6.icmpv6Message.icmpv6MessegeType.echoRequestMessage.checksum-19",
        "order": ["type", "code", "identifier", "sequence_number", "checksum"],
    }

    def __init__(self, ixnetworkapi):
        self._api = ixnetworkapi
        self.ixn_config = None
        self.traffic_index = 1
        self.egress_only_tracking_index = 1
        self.has_latency = False
        self._flow_timeout = 10
        self.flows_has_latency = []
        self.flows_has_timestamp = []
        self.flows_has_loss = []
        self.port_egress_only_tracking = {}
        self.logger = get_ixnet_logger(__name__)
        self._rocev2 = RoCEv2(self)

    def _get_search_payload(self, parent, child, properties, filters):
        self.logger.debug(
            "Searching parent {} child {} with properties {} filters {}".format(
                parent, child, properties, filters
            )
        )
        payload = {
            "selects": [
                {
                    "from": parent,
                    "properties": [],
                    "children": [
                        {
                            "child": child,
                            "properties": properties,
                            "filters": filters,
                        }
                    ],
                    "inlines": [],
                }
            ]
        }
        url = "{}/operations/select?xpath=true".format(
            self._api.assistant._ixnetwork.href
        )
        self.logger.debug("Return of _get_search_payload:")
        self.logger.debug("\turl : %s" % url)
        self.logger.debug("\tpayload : %s" % payload)
        return (url, payload)

    def _export_config(self):
        self.logger.debug("Exporting config")
        href = "%sresourceManager" % self._api._ixnetwork.href
        url = "%s/operations/exportconfig" % href
        payload = {
            "arg1": href,
            "arg2": ["/traffic/trafficItem/descendant-or-self::*"],
            "arg3": True,
            "arg4": "json",
        }
        res = self._api._request("POST", url=url, payload=payload)
        return json.loads(res["result"])

    def _importconfig(self, imports):
        imports["xpath"] = "/"
        href = "%sresourceManager" % self._api._ixnetwork.href
        url = "%s/operations/importconfig" % href
        json_dump = json.dumps(imports)
        self.logger.debug("import traffic config")
        self.logger.debug("{}".format(json_dump))
        payload = {
            "arg1": href,
            "arg2": json_dump,
            "arg3": False,
            "arg4": "suppressNothing",
            "arg5": True,
        }
        try:
            response = self._api._request("POST", url=url, payload=payload)
        except Exception as e:
            # For large traffic configs the REST API can return a 202
            # (in-progress) and then fail to resolve the polling URL.
            # IxNetwork typically applies the configuration successfully
            # despite this error, so we log a warning and continue.
            self.logger.warning(
                "Traffic config import request failed; the configuration "
                "may still have been applied by IxNetwork. Error: %s" % e
            )
            return
        self.logger.debug(str(response))
        if (
            response["result"].get("errata") is not None
            and response["result"]["errata"] != []
        ):
            self._api.get_json_import_errors()
            raise SnappiIxnException(
                400, "{}".format(response["result"]["errata"])
            )

    def get_ports_encap(self, config):
        self.logger.debug("Extracting Port Encapsulation")
        ixn = self._api.assistant._ixnetwork
        myfilter = [{"property": "name", "regex": ".*"}]
        url, payload = self._get_search_payload(
            "/",
            "(?i)^(vport)$",
            ["name"],
            myfilter,
        )
        result = ixn._connection._execute(url, payload)
        vports = {}
        self.logger.debug(str(result))
        for vp in result:
            if vp.get("vport") is None:
                continue
            for v in vp["vport"]:
                vports[v["name"]] = v["xpath"]
        self.logger.debug("Encapsulated VPorts : %s" % vports)
        return vports

    def get_device_info(self, config):
        self.logger.debug("Extracting device information")
        if len(config.devices) == 0:
            return {}
        dev_names = []
        for f in config.flows:
            if f.tx_rx.choice == "port":
                continue
            dev_names.extend(f.tx_rx.device.tx_names)
            dev_names.extend(f.tx_rx.device.rx_names)
        dev_names = list(set(dev_names))
        if dev_names == []:
            return {}
        paths = {}
        for i, dev_name in enumerate(dev_names):
            traffic_endpoint_dev_name = self._api.get_device_traffic_endpoint(
                dev_name
            )
            if traffic_endpoint_dev_name is None:
                traffic_endpoint_dev_name = dev_name
            paths[dev_name] = {
                "dev_info": self._api.ixn_objects.get(
                    traffic_endpoint_dev_name
                )
            }
            paths[dev_name]["type"] = self._api.get_device_encap(dev_name)
        self.logger.debug("Device Information : %s" % paths)
        return paths

    def get_ixn_config(self, config):
        self.logger.debug("getting ixn config")
        ixn = self._api.assistant._ixnetwork
        myfilter = [{"property": "name", "regex": ".*"}]
        url, payload = self._get_search_payload(
            "/traffic",
            "(?i)^(trafficItem|enableEgressOnlyTracking|egressOnlyTracking|enableEgressOnlyTxStats|configElement|frameRate"
            "|frameSize|framePayload|transmissionControl|stack|field|highLevelStream"
            "|tracking|transmissionDistribution)$",
            [
                "name",
                "trafficType",
                "type",
                "rate",
                "duration",
                "displayName",
                "valueFormat",
            ],
            myfilter,
        )
        self.ixn_config = None
        tr = self.create_traffic(config)
        imports = {}
        imports["traffic"] = tr
        self._importconfig(imports)
        result = ixn._connection._execute(url, payload)
        # importconfig may not create configElement on some IxNetwork versions.
        # Call Generate() for any traffic item missing configElement, then
        # re-query.  Raw and device (ipv4/ipv6) items both need this.
        traffic_items = result[0].get("trafficItem") or []
        needs_generate = any(
            ti.get("configElement") is None for ti in traffic_items
        )
        if needs_generate:
            try:
                all_items = self._api._ixnetwork.Traffic.TrafficItem.find()
                for ti in all_items:
                    ti.Generate()
                result = ixn._connection._execute(url, payload)
            except Exception:
                pass
        return result

    def remove_ixn_traffic(self):
        self.logger.debug("Removing Traffic Items")
        if len(self._api._ixnetwork.Traffic.TrafficItem.find()) > 0:
            # with Timer(self._api, "Remove Flows"):
            start_states = [
                "txStopWatchExpected",
                "locked",
                "started",
                "startedWaitingForStats",
                "startedWaitingForStreams",
                "stoppedWaitingForStats",
            ]
            state = self._api._ixnetwork.Traffic.State
            if state in start_states:
                self._api._ixnetwork.Traffic.StopStatelessTrafficBlocking()
            url = "%s/traffic/trafficItem" % self._api._ixnetwork.href
            self._api._request("DELETE", url)
            self._api._ixnetwork.Traffic.TrafficItem.find().refresh()
        self.traffic_index = 1

        if len(self._api._ixnetwork.Traffic.EgressOnlyTracking.find()) > 0:
            url = "%s/traffic/egressOnlyTracking" % self._api._ixnetwork.href
            self._api._request("DELETE", url)
            self._api._ixnetwork.Traffic.EgressOnlyTracking.find().refresh()
        self.egress_only_tracking_index = 1

    def _gen_dev_endpoint(self, devices, portId, names, endpoints, scalable_endpoints):
        self.logger.debug("Generating Device Endpoints with names %s" % names)
        while len(names) > 0:
            gen_name = None
            name = names[0]
            dev_info = devices[name]["dev_info"]
            xpath = dev_info.xpath
            cmp_names = set(dev_info.names)
            if len(cmp_names) > 0:
                inter_names = cmp_names.intersection(set(names))
                # Optimization opportunity: when only a subset of a compacted
                # device group's names are requested (inter_names < cmp_names),
                # the current path falls back to per-device scalable_endpoints
                # entries. A future improvement could batch these into a single
                # endpoint range entry to reduce payload size.
                if len(inter_names) == len(cmp_names):
                    endpoints.append(xpath)
                    gen_name = inter_names
                else:
                    gen_name = name
                    scalable_endpoints.append(
                        {
                            "arg1": xpath,
                            "arg2": portId,
                            "arg3": 1,
                            "arg4": dev_info.index + 1,
                            "arg5": dev_info.multiplier,
                        }
                    )
            else:
                gen_name = name
                endpoints.append(xpath)
            if not isinstance(gen_name, set):
                gen_name = {gen_name}
            names = list(set(names).difference(gen_name))
        self.logger.debug("endpoints : %s" % endpoints)
        self.logger.debug("scalable_endpoints : %s" % scalable_endpoints)

    def create_traffic(self, config):
        self.logger.debug("Creating Traffic")
        flows = config.flows
        tr = {"xpath": "/traffic", "trafficItem": []}
        ports = self.get_ports_encap(config)
        portId = 1
        portCount = len(config.ports)
        devices = self.get_device_info(config)
        for index, flow in enumerate(flows):
            flow_name = flow._properties.get("name")
            self.logger.debug("Creating Traffic Item %s" % flow_name)
            if flow_name is None:
                raise Exception("name shall not be null for flows")
            if flow._properties.get("tx_rx") is None:
                msg = (
                    "Please configure the flow endpoint"
                    "for flow indexed at %s" % index
                )
                raise Exception(msg)
            self._endpoint_validation(flow)
            if flow.tx_rx.choice is None:
                msg = "Flow endpoint needs to be either port or device"
                raise Exception(msg)

            tr_xpath = "/traffic/trafficItem[%d]" % self.traffic_index
            tr["trafficItem"].append(
                {
                    "xpath": tr_xpath,
                    "name": "%s" % flow.name,
                    "srcDestMesh": self._get_mesh_type(flow),
                    "biDirectional": self._get_bidirectional(flow),
                }
            )

            tr["trafficItem"][-1]["endpointSet"] = [
                {
                    "xpath": tr["trafficItem"][-1]["xpath"]
                    + "/endpointSet[1]",
                }
            ]
            if flow.tx_rx.choice == "port":
                tr_type = "raw"
                ep = getattr(flow.tx_rx, "port")
                tx_objs, rx_objs = self._get_port_endpoints(
                    ep, ports, flow.name
                )
                tr["trafficItem"][-1]["endpointSet"][0]["sources"] = [
                    o for o in tx_objs
                ]
                tr["trafficItem"][-1]["endpointSet"][0]["destinations"] = [
                    o for o in rx_objs
                ]
            else:
                ep = getattr(flow.tx_rx, "device")
                tr_type = devices[ep.tx_names[0]]["type"]
                source = []
                destinations = []
                scalable_sources = []
                scalable_destinations = []
                self._gen_dev_endpoint(
                    devices, portId, ep.tx_names, source, scalable_sources
                )
                if self._api._port_compaction:
                    portId = portId + 1
                else:
                    portId = 1
                if portId > portCount:
                    portId = 1
                self._gen_dev_endpoint(
                    devices, portId, ep.rx_names, destinations, scalable_destinations
                )
                if self._api._port_compaction:
                    portId = portId + 1
                else:
                    portId = 1
                if portId > portCount:
                    portId = 1
                if len(source) > 0:
                    tr["trafficItem"][-1]["endpointSet"][0]["sources"] = source
                if len(destinations) > 0:
                    tr["trafficItem"][-1]["endpointSet"][0][
                        "destinations"
                    ] = destinations
                if len(scalable_sources) > 0:
                    tr["trafficItem"][-1]["endpointSet"][0][
                        "scalableSources"
                    ] = scalable_sources
                if len(scalable_destinations) > 0:
                    tr["trafficItem"][-1]["endpointSet"][0][
                        "scalableDestinations"
                    ] = scalable_destinations

            tr["trafficItem"][-1]["trafficType"] = tr_type
            if tr_type == "raw":
                tr["trafficItem"][-1]["configElement"] = self.config_raw_stack(
                    tr_xpath, self._flows_packet[index]
                )
            self.traffic_index += 1
            self.logger.debug(
                "Flow %s converted to %s" % (flow_name, tr["trafficItem"][-1])
            )

        # egress only tracking
        if len(config.egress_only_tracking) > 0:
            tr["egressOnlyTracking"] = []
            tr["enableEgressOnlyTracking"] = True
            # enable Tx statistics
            tr["enableEgressOnlyTxStats"] = True
        for snappi_eotr in config.egress_only_tracking:
            eotr_port_name = snappi_eotr.port_name
            eotr_xpath = (
                "/traffic/egressOnlyTracking[%d]"
                % self.egress_only_tracking_index
            )
            tr["egressOnlyTracking"].append(
                {
                    "xpath": eotr_xpath,
                    "port": ports.get(eotr_port_name),
                    "enabled": True,
                }
            )
            eotr = tr["egressOnlyTracking"][-1]
            # signature
            for f in snappi_eotr.filters:
                tr["trafficItem"][-1]["enableMacsecEgressOnlyAutoConfig"] = False
                if f.choice == "auto_macsec":
                    # Tweleve bytes 00 AB CD EF 00 00 00 00 00 00 PQ RS signature is set at offset 2.
                    # 0xABCDEF is value of common last three bytes of all ethernet addresses of all MACsec devices with "encrypt_only" crypto engine.
                    #
                    # 0xPQRS is ethernet type. When MACsec header is the first ethernet type, it is 0x88E5
                    # When clear text VLAN enabled, it is TPID e.g. 0x8810.
                    tr["trafficItem"][-1]["enableMacsecEgressOnlyAutoConfig"] = True
                    others = Macsec.engines_on_port(
                        self._api.snappi_config, eotr_port_name
                    ) - {"encrypt_only"}
                    if len(others) > 0:
                        self._api.warning(
                            "auto_macsec filter on port %s: the signature is "
                            "specific to encrypt_only devices, but the port "
                            "has %s secure entities. Their frames are not "
                            "matched" % (eotr_port_name, ", ".join(sorted(others)))
                        )
                    self.logger.debug(
                        "Auto MACsec filter. MACsec auto signature is applied as filter for egress only tracking at port %s"
                        % eotr_port_name
                    )
                elif f.choice == "none":
                    msg =  (
                        "None filter. Egress only traffic signature is reset so that all packets are filtered in at port %s. Please ensure that there is no device with protocols configured on this port or this port is not part of ann LACP LAG."
                        % eotr_port_name
                    )
                    self._api.warning(msg)
                    # Filter in all packets
                    eotr["signatureLengthType"] = "fourByte"
                    eotr["signatureOffset"] = 0
                    eotr["signatureMask"] = "FFFFFFFF"
                    eotr["signatureValue"] = "00000000"
                else:
                    msg = (
                        "Unknown filter. Only auto_macsec and none filtes are supported for egress only tracking at port %s"
                        % eotr_port_name
                    )
                    raise Exception(msg)

            snappi_eotr_mts = snappi_eotr.metric_tags
            if len(snappi_eotr_mts) == 0:
                msg = (
                    "At least one metric tag shall be configured in egress_only_tracking at port %s"
                    % eotr_port_name
                )
                raise Exception(msg)
            elif len(snappi_eotr_mts) > 3:
                msg = (
                    "At most three metric tag can be configured in egress_only_tracking at port %s"
                    % eotr_port_name
                )
                raise Exception(msg)

            # egress only tracking V2 with Tx offset adjustment capability
            eotr["egressV2"] = []
            mt_index = 0
            self.port_egress_only_tracking[eotr_port_name] = None
            per_port_mts = []

            # egress only tracking result option
            per_port_mt_dict_result = {}
            per_port_mt_dict_result["enable_timestamps"] = (
                snappi_eotr.enable_timestamps
            )
            per_port_mt_dict_result["metric_tags"] = []

            for snappi_mt in snappi_eotr_mts:
                result = self.eotr_mt_bit_offset_length_to_4byte_clear_mask(snappi_mt.rx_offset, snappi_mt.length)
                if len(result) == 2:
                    # Tx offset adjsutment is required when offsets of tracked metric is not same in Tx/ Rx packets. Unit bytes.
                    tx_offset_adjustment = 0
                    if snappi_mt.tx_offset.choice == "custom" and snappi_mt.tx_offset.custom.value is not None:
                        tx_offset_adjustment = self.word_aligned_byte_offset(snappi_mt.tx_offset.custom.value) - result[0]

                    mt_dict = { "arg1": result[0], "arg2": result[1], "arg3": tx_offset_adjustment }
                    eotr["egressV2"].append(mt_dict)
                    mt_dict_entry_result = { "name": snappi_mt.name, "length": snappi_mt.length }
                    per_port_mt_dict_result["metric_tags"].append(mt_dict_entry_result)
                else:
                    raise ValueError(
                        "%s metric tag has length error" % snappi_mt.name
                    )
                mt_index += 1
            if len(per_port_mt_dict_result["metric_tags"]) > 0:
                self.port_egress_only_tracking[eotr_port_name] = (
                    per_port_mt_dict_result
                )
            self.egress_only_tracking_index += 1
        return tr

    def word_aligned_byte_offset(self, offset_in_bits):
        # Word (2 bytes) aligned offset of the first byte in mask. Offset starts from beginning of frame.
        word_aligned_first_byte_offset = offset_in_bits // 16
        return word_aligned_first_byte_offset*2

    def eotr_mt_bit_offset_length_to_4byte_clear_mask(self, offset_in_bits, length_in_bits):
        result = {}

        if length_in_bits < 1:
            # minimum length 1
            return []
        elif length_in_bits > 32:
            # maximum length 4 bytes i.e. 32 bits
            return []

        # Bit offset of the first clear mask bit within the first byte in mask
        first_bit_offset = offset_in_bits % 16

        # Compute masked bits only
        mask = 0
        for bit in range(length_in_bits):
            mask = mask << 1
            mask |= 1

        # Position masked bits with 4 bytes
        mask = mask << (32 - length_in_bits - first_bit_offset)
        # Invert to clear mask
        mask = ~mask

        # Clear mask bytes
        mask_byte0 = (mask >> 24) & 0xFF
        mask_byte1 = (mask >> 16) & 0xFF
        mask_byte2 = (mask >> 8) & 0xFF
        mask_byte3 = (mask >> 0) & 0xFF

        # Convert to hex string
        mask_bytes = [mask_byte0, mask_byte1, mask_byte2, mask_byte3]
        mask_bytes_str = "".join("{:02x}".format(x) for x in mask_bytes)

        return [self.word_aligned_byte_offset(offset_in_bits), mask_bytes_str]

    def _get_srv6_stack_name(self, header):
        """Return IxN stack alias for an ipv6_extension_header based on inner choice."""
        try:
            routing = header.routing
            if routing.choice == "segment_routing_usid":
                return "ipv6GSRHType4"
        except Exception:
            pass
        return "ipv6RoutingType4"

    @staticmethod
    def _ipv6_to_hex(ipv6_str):
        """Convert IPv6 address string to 32-char hex string (for G-SRH hex fields)."""
        import socket
        import binascii
        packed = socket.inet_pton(socket.AF_INET6, ipv6_str)
        return binascii.hexlify(packed).decode("ascii")

    @staticmethod
    def _pack_usid_container(dst_usids_obj):
        """Pack a uSID container object into a 128-bit IPv6 address string.

        NEXT-CSID / REPLACE-CSID first container (locator_length > 0):
          LB (locator_length high-order bits of locator) || CSID-1 || ... || EoC zeros.
          RFC 9800 Sections 4.1 and 4.2 (first container).

        REPLACE-CSID packed containers (locator_length = 0, RFC 9800 Section 4.2 Figure 4):
          Exactly K = floor(128 / LNFL) CSIDs in wire order (MSB first).
          usids[0] -> slot 0 (MSB), usids[-1] -> slot K-1 (LSB, processed first).
          Unused slots must be supplied as "00000000" (32-bit) or "0000" (16-bit).
          LNFL is inferred from hex string width (8 chars=32-bit, K=4; 4 chars=16-bit, K=8).

        Returns None if dst_usids_obj is None or usids list is empty.
        """
        import socket
        if dst_usids_obj is None:
            return None
        loc_p = dst_usids_obj.get("locator", True)
        locator_str = "::"
        if loc_p is not None and loc_p.get("choice") == "value":
            locator_str = loc_p.get("value") or "::"
        lb_bits = 32
        ll_p = dst_usids_obj.get("locator_length", True)
        if ll_p is not None and ll_p.get("choice") == "value":
            _val = ll_p.get("value")
            lb_bits = int(_val) if _val is not None else 32
        # usids is a plain string array (API simplified from wrapper objects)
        if dst_usids_obj.usids is None:
            return None
        usid_hex_list = list(dst_usids_obj.usids)
        if not usid_hex_list:
            return None

        if lb_bits == 0:
            # REPLACE-CSID packed containers: exactly K CSIDs in wire order (MSB first).
            # usids[0] -> slot 0 (MSB), usids[-1] -> slot K-1 (LSB, processed first).
            result = 0
            for i, usid_hex in enumerate(usid_hex_list):
                bit_width = len(usid_hex) * 4
                shift = 128 - (i + 1) * bit_width
                result |= int(usid_hex, 16) << shift
        else:
            # NEXT-CSID or REPLACE-CSID first container: LB || CSID-1 || ... || zeros.
            lb_bytes = socket.inet_pton(socket.AF_INET6, locator_str)
            lb_int = int.from_bytes(lb_bytes, "big")
            mask = ((1 << lb_bits) - 1) << (128 - lb_bits)
            result = lb_int & mask
            offset = lb_bits
            for usid_hex in usid_hex_list:
                bit_width = len(usid_hex) * 4
                result |= int(usid_hex, 16) << (128 - offset - bit_width)
                offset += bit_width

        return socket.inet_ntop(socket.AF_INET6, result.to_bytes(16, "big"))

    def _apply_dst_usids(self, hdr_json, snappi_ipv6):
        """If dst_usids is set on the IPv6 header, pack it and override the dstIP field."""
        try:
            dst_usids = snappi_ipv6.get("dst_usids", True)
        except Exception:
            return
        if dst_usids is None:
            return
        packed = self._pack_usid_container(dst_usids)
        if packed is None:
            return
        for f in hdr_json.get("field", []):
            if "dstIP" in f.get("xpath", ""):
                f["valueType"] = "singleValue"
                f["singleValue"] = packed
                f["activeFieldChoice"] = False
                f["auto"] = False
                break

    def _configure_srv6_stack(self, xpath, stacks, snappi_header, next_header=59):
        """Build IxN JSON for SRH stacks (ipv6RoutingType4 / ipv6GSRHType4).

        Handles both segment_routing (standard SRH with IPv6 segment list) and
        segment_routing_usid (G-SRH with hex segment list for slots 1-16).

        next_header: IPv6 Next Header value for the byte immediately following
        this SRH on wire. 4=IPv4-in-SRv6, 41=IPv6-in-SRv6, 59=No Next Header.
        IxNetwork defaults to 59; callers must pass the correct value when an
        inner IP payload follows.
        """
        routing = snappi_header.routing
        routing_choice = routing.choice  # "segment_routing" or "segment_routing_usid"

        if routing_choice == "segment_routing_usid":
            stack_prefix = "ipv6GSRHType4"
            srh = routing.segment_routing_usid
            is_usid = True
        else:
            stack_prefix = "ipv6RoutingType4"
            srh = routing.segment_routing
            is_usid = False

        srh_base = "%s.segmentRoutingHeader" % stack_prefix
        header = {"xpath": xpath, "field": []}
        stacks.append(header)

        def field_xpath(alias):
            return {"xpath": "%s/field[@alias = '%s']" % (xpath, alias)}

        def add_pattern(alias, pattern_obj):
            f = field_xpath(alias)
            self._config_field_pattern(snappi_field=pattern_obj, field_json=f)
            header["field"].append(f)

        # nextHeader: first byte of SRH wire format — what protocol follows.
        # Must be set explicitly; IxNetwork default (59) is wrong for inner IP.
        f_nh = field_xpath("%s.nextHeader-1" % srh_base)
        f_nh["valueType"] = "singleValue"
        f_nh["singleValue"] = next_header
        f_nh["activeFieldChoice"] = False
        f_nh["auto"] = False
        header["field"].append(f_nh)

        # hdrExtLen: RFC 8754 = (total_SRH_bytes - 8) / 8.
        # For ipv6RoutingType4 IxN always appends a fixed 64-byte TLV template
        # (Ingress + Egress + Opaque + Padding TLVs) after the segment list.
        # Those 64 bytes = 8 extra hdrExtLen units that the receiver needs in
        # order to correctly skip the SRH and find the inner IP payload.
        # For ipv6GSRHType4 there is no such template; units = 0.
        n_segs = len(list(srh.segment_list))
        if n_segs > 0:
            tlv_units = 0 if is_usid else 8
            f_hel = field_xpath("%s.hdrExtLen-2" % srh_base)
            f_hel["valueType"] = "singleValue"
            f_hel["singleValue"] = n_segs * 2 + tlv_units
            f_hel["activeFieldChoice"] = False
            f_hel["auto"] = False
            header["field"].append(f_hel)

        # segments_left
        sl = srh.get("segments_left", True)
        if sl is not None:
            add_pattern("%s.segmentsLeft-4" % srh_base, sl)

        # last_entry
        le = srh.get("last_entry", True)
        if le is not None:
            add_pattern("%s.lastEntry-5" % srh_base, le)

        # flags: standard SRH exposes protected (pFlag-7) and alert (aFlag-9).
        # uSID SRH flags are not pushed to IxNetwork — G-SRH defaults to 0x00.
        if not is_usid:
            flags = srh.get("flags", True)
            if flags is not None:
                prot = flags.get("protected", True)
                if prot is not None:
                    add_pattern("%s.flags.pFlag-7" % srh_base, prot)
                alert = flags.get("alert", True)
                if alert is not None:
                    add_pattern("%s.flags.aFlag-9" % srh_base, alert)

        # tag
        tag = srh.get("tag", True)
        if tag is not None:
            add_pattern("%s.tag-12" % srh_base, tag)

        # segment_list: slot numbering is 1-indexed; alias_num = 12 + slot_num.
        # SID slot fields beyond slot 1 have optionalEnabled=false in IxN by
        # default. importConfig silently ignores value updates for disabled fields.
        # Setting optionalEnabled=true in the same batch enables the field.
        #
        # For G-SRH (is_usid=True): each 128-bit IPv6 uSID maps to 4 consecutive
        # 32-bit IxN GSID slots. slot_num advances by 4 per IPv6 address.
        # For standard SRH (is_usid=False): one slot per IPv6 address.
        import socket as _socket
        import binascii as _binascii

        slot_num = 1
        for seg in srh.segment_list:
            if is_usid:
                # Each segment carries locator/locator_length/usids fields
                # (FlowIpv6SegmentRoutingUsidSegment). Pack them into a 128-bit
                # uSID container IPv6 address, then split into 4 x 32-bit pieces
                # for the consecutive IxN G-SRH GSID slots.
                container = self._pack_usid_container(seg) or "::"
                packed = _socket.inet_pton(_socket.AF_INET6, container)
                for piece_idx in range(4):
                    piece = packed[piece_idx * 4:(piece_idx + 1) * 4]
                    hex_piece = _binascii.hexlify(piece).decode("ascii")
                    alias_num = 12 + slot_num
                    alias = "%s.segmentList.ipv6SID%d-%d" % (
                        srh_base, slot_num, alias_num
                    )
                    f = field_xpath(alias)
                    f["valueType"] = "singleValue"
                    f["singleValue"] = hex_piece
                    f["optionalEnabled"] = True
                    f["activeFieldChoice"] = False
                    f["auto"] = False
                    header["field"].append(f)
                    slot_num += 1
            else:
                # Standard SRH: one 128-bit IPv6 slot per segment.
                seg_pattern = seg.get("segment", True)
                if seg_pattern is None:
                    slot_num += 1
                    continue
                alias_num = 12 + slot_num
                alias = "%s.segmentList.ipv6SID%d-%d" % (
                    srh_base, slot_num, alias_num
                )
                f = field_xpath(alias)
                self._config_field_pattern(snappi_field=seg_pattern, field_json=f)
                f["optionalEnabled"] = True
                header["field"].append(f)
                slot_num += 1

        # SRH optional TLVs (standard SRH only; G-SRH has no TLV section)
        if not is_usid:
            self._configure_srh_tlvs(srh, srh_base, field_xpath, header)

    def _configure_srh_tlvs(self, srh, srh_base, field_xpath, header):
        """Append SRH optional TLV fields (RFC 9259) to the header field list.

        Each TLV is optional in IxNetwork's template; fields are enabled by
        setting optionalEnabled=true. Only TLVs with at least one non-None
        OTG field are written to the IxN JSON.

        The four TLV type fields are always enabled first so that IxNetwork
        emits its full 64-byte TLV template area after the segment list.
        This keeps hdrExtLen = n_segs*2 + 8 accurate for inner-IP offset
        calculation. User-configured values are applied on top and override
        the defaults.
        """
        for _alias in [
            "%s.srhTLVs.sripv6IngressNodeTLV.tclType-33" % srh_base,
            "%s.srhTLVs.sripv6EgressNodeTLV.tclType-38" % srh_base,
            "%s.srhTLVs.sripv6OpaqueContainerTLV.tclType-43" % srh_base,
            "%s.srhTLVs.sripv6PaddingTLV.tclType-55" % srh_base,
        ]:
            _f = field_xpath(_alias)
            _f["optionalEnabled"] = True
            header["field"].append(_f)

        tlv_defs = [
            # (otg_attr, tlv_path_prefix, alias_base, field_specs)
            # field_specs: list of (otg_sub_attr, alias_suffix, is_pattern)
            ("ingress_node_tlv", "srhTLVs.sripv6IngressNodeTLV",
             [("type",     "tclType-33",     True),
              ("length",   "tclLength-34",   True),
              ("reserved", "tclReserved-35", True),
              ("value",    "tclValue-37",    True)]),
            ("egress_node_tlv", "srhTLVs.sripv6EgressNodeTLV",
             [("type",     "tclType-38",     True),
              ("length",   "tclLength-39",   True),
              ("reserved", "tclReserved-40", True),
              ("value",    "tclValue-42",    True)]),
            ("opaque_tlv", "srhTLVs.sripv6OpaqueContainerTLV",
             [("type",   "tclType-43",   True),
              ("length", "tclLength-44", True),
              ("value",  "tclValue-47",  True)]),
            ("pad_tlv", "srhTLVs.sripv6PaddingTLV",
             [("type",   "tclType-55",   True),
              ("length", "tclLength-56", True)]),
        ]
        for otg_attr, tlv_path, field_specs in tlv_defs:
            try:
                tlv_obj = srh.get(otg_attr, True)
            except AttributeError:
                continue
            if tlv_obj is None:
                continue
            for sub_attr, alias_suffix, is_pattern in field_specs:
                sub_val = tlv_obj.get(sub_attr, True)
                if sub_val is None:
                    continue
                alias = "%s.%s.%s" % (srh_base, tlv_path, alias_suffix)
                f = field_xpath(alias)
                if is_pattern:
                    self._config_field_pattern(snappi_field=sub_val, field_json=f)
                f["optionalEnabled"] = True
                header["field"].append(f)

    @staticmethod
    def _force_inner_field(hdr, field_prefix, value):
        """Force a field to a fixed singleValue unless the user already set one.

        IxNetwork auto-compute for length/offset fields does not propagate
        through an SRH encapsulation boundary. Call this for any field inside
        an SRH payload that IxNetwork normally derives automatically.
        Overrides fields that are unset or set to any valueType other than
        singleValue (e.g. "auto" defaults from the snappi object model).
        """
        for f in hdr.get("field", []):
            if field_prefix in f.get("xpath", "") and f.get("valueType") != "singleValue":
                f["valueType"] = "singleValue"
                f["singleValue"] = value
                f["activeFieldChoice"] = False
                f["auto"] = False
                break

    def config_raw_stack(self, xpath, packet):
        ce_path = "%s/configElement[1]" % xpath
        config_elem = {"xpath": ce_path, "stack": []}
        prev_was_srh = False
        inside_srh_payload = False  # True for every header that follows an SRH
        for i, header in enumerate(packet):
            header_choice = self._getUhdHeader(header.parent.choice)
            if header_choice == "ipv6_extension_header":
                # Peek at the next stack to set SRH nextHeader correctly.
                # IxNetwork defaults to 59 (No Next Header); inner IP needs 4 or 41.
                next_hdr = 59
                if i + 1 < len(packet):
                    next_choice = self._getUhdHeader(packet[i + 1].parent.choice)
                    next_hdr = {"ipv4": 4, "ipv6": 41}.get(next_choice, 59)
                stack_name = self._get_srv6_stack_name(header)
                header_xpath = "%s/stack[@alias = '%s-%d']" % (
                    ce_path, stack_name, i + 1
                )
                self._configure_srv6_stack(
                    header_xpath, config_elem["stack"], header, next_header=next_hdr
                )
                prev_was_srh = True
                inside_srh_payload = True
                continue
            stack_name = self._HEADER_TO_TYPE.get(header_choice)
            if stack_name == "macsec":
                raise NotImplementedError(
                    "%s stack in raw traffic is not implemented. Please enable MACsec in ethernet device and configure traffic between device endpoints."
                    % stack_name
                )
            header_xpath = "%s/stack[@alias = '%s-%d']" % (
                ce_path,
                stack_name,
                i + 1,
            )
            hdr = self._append_header(
                header_xpath, config_elem["stack"], header, is_raw_traffic=True
            )
            if header_choice == "ipv6":
                self._apply_dst_usids(hdr, header)
            # For headers inside SRH encapsulation, IxNetwork auto-compute does
            # not propagate through the SRH boundary. Each check below is
            # independent — all three can apply in a single loop iteration if
            # the conditions somehow overlap, but in practice only the one
            # matching header_choice will fire.
            if inside_srh_payload:
                # IPv4 protocol field: only knowable when IPv4 is the stack
                # directly after the SRH (prev_was_srh), because we must peek
                # at the next stack to derive TCP=6 or UDP=17.
                if header_choice == "ipv4" and prev_was_srh and i + 1 < len(packet):
                    next_choice = self._getUhdHeader(packet[i + 1].parent.choice)
                    proto_num = {"tcp": 6, "udp": 17}.get(next_choice)
                    if proto_num is not None:
                        self._force_inner_field(
                            hdr, "ipv4.header.protocol", proto_num
                        )
                # TCP data offset: standard header is 20 bytes = 5 × 32-bit words.
                if header_choice == "tcp":
                    self._force_inner_field(hdr, "tcp.header.dataOffset", 5)
                # UDP length: header (8 bytes) + payload. No raw payload in these
                # traffic frames so the minimum value is 8.
                if header_choice == "udp":
                    self._force_inner_field(hdr, "udp.header.length", 8)
            prev_was_srh = False
        return [config_elem]

    def _get_rx_port_names(self, ep, flow_name):
        """Return the list of rx port names of a port endpoint, taken from
        either rx_names or the single rx_name."""
        rx_names = ep.rx_names
        rx_name = ep.rx_name
        has_names = rx_names is not None and len(rx_names) > 0
        if has_names and rx_name is not None:
            raise ValueError(
                "Only one of port rx_name and rx_names can be set "
                "in flow %s" % flow_name
            )
        if has_names:
            if len(rx_names) != len(set(rx_names)):
                raise ValueError(
                    "All names in port rx_names must be unique "
                    "for flow %s" % flow_name
                )
            return list(rx_names)
        if rx_name is None:
            raise ValueError(
                "Either port rx_name or rx_names must be set "
                "in flow %s" % flow_name
            )
        return [rx_name]

    def _get_port_endpoints(self, ep, ports, flow_name):
        """Return (tx_objs, rx_objs) IxNetwork protocol xpaths for a port
        endpoint."""
        if ep.tx_name is None:
            raise ValueError(
                "Port tx_name must be set in flow %s" % flow_name
            )
        names = [ep.tx_name] + self._get_rx_port_names(ep, flow_name)
        for name in names:
            if ports.get(name) is None:
                raise NameError(
                    "Port %s used in flow %s does not exist"
                    % (name, flow_name)
                )
        tx_objs = ["%s/protocols" % ports.get(ep.tx_name)]
        rx_objs = [
            "%s/protocols" % ports.get(n)
            for n in self._get_rx_port_names(ep, flow_name)
        ]
        return tx_objs, rx_objs

    def _get_mesh_type(self, flow):
        self.logger.debug("Getting mesh type")
        if flow.tx_rx.choice == "port":
            if len(self._get_rx_port_names(flow.tx_rx.port, flow.name)) > 1:
                mesh_type = "manyToMany"
            else:
                mesh_type = "oneToOne"
        else:
            device = flow.tx_rx.device
            if device.mode == "mesh" or device.mode is None:
                mesh_type = "manyToMany"
            else:
                mesh_type = "oneToOne"
                if len(device.tx_names) != len(device.rx_names):
                    raise ValueError(
                        "Length of device tx_names and rx_names "
                        "must be same for device mode ONE_TO_ONE in flow %s"
                        % flow.name
                    )
        self.logger.debug("mesh type : %s" % mesh_type)
        return mesh_type

    def _get_bidirectional(self, flow):
        """Return whether the flow's device endpoints request bidirectional
        traffic. When enabled, IxNetwork creates traffic sub-flows on both the
        forward (tx_names -> rx_names) and reverse (rx_names -> tx_names)
        directions. Only device endpoints support this; port endpoints are
        always unidirectional.
        """
        if flow.tx_rx.choice == "device":
            bidirectional = flow.tx_rx.device.bidirectional
            if bidirectional is None:
                return False
            return bool(bidirectional)
        return False

    def _endpoint_validation(self, flow):
        if flow.tx_rx.choice is None:
            raise ValueError(
                "%s Flow.tx_rx property cannot be None" % flow.name
            )
        if flow.tx_rx.choice == "device":
            device = flow.tx_rx.device
            if not isinstance(device.tx_names, list) or not isinstance(
                device.rx_names, list
            ):
                raise ValueError(
                    "device tx_names and rx_names must be a list "
                    "in flow %s" % flow.name
                )
            if len(device.tx_names) != len(set(device.tx_names)):
                raise ValueError(
                    "All names in device tx_names "
                    "must be unique for flow %s" % flow.name
                )
            if len(device.rx_names) != len(set(device.rx_names)):
                raise ValueError(
                    "All names in device rx_names "
                    "must be unique for flow %s" % flow.name
                )

    def copy_flow_packet(self, config):
        self._flows_packet = []
        for flow in config.flows:
            flow_packet = []
            for pkt in flow.packet:
                parent = pkt.parent.__deepcopy__(None)
                head = parent.get(parent.choice)
                head._parent = parent
                flow_packet.append(head)
            self._flows_packet.append(flow_packet)
        return

    def config(self):
        """Configure config.flows onto Ixnetwork.Traffic.TrafficItem

        CRUD
        ----
        - DELETE any TrafficItem.Name that does not exist in config.flows
        - CREATE TrafficItem for any config.flows[*].name that does not exist
        - UPDATE TrafficItem for any config.flows[*].name that exists
        """
        with Timer(self._api, "Flows configuration"):
            self._config = self._api.snappi_config
            if len(self._config.flows) == 0:
                self.remove_ixn_traffic()
                return
            self.remove_ixn_traffic()
            self.copy_flow_packet(self._config)
            ixn_traffic_item = self.get_ixn_config(self._config)[0]
            self.flows_has_latency = []
            self.flows_has_timestamp = []
            self.flows_has_loss = []
            self.latency_mode = None
            if ixn_traffic_item.get("trafficItem") is None:
                raise SnappiIxnException(
                    500,
                    "IxNetwork did not return a trafficItem after Generate(); "
                    "verify that traffic endpoints are correctly configured.",
                )
            ixn_traffic_item = ixn_traffic_item.get("trafficItem")
            tr_json = {"traffic": {"xpath": "/traffic", "trafficItem": []}}
            self._ensure_lag_member_levels(ixn_traffic_item)
            for i, flow in enumerate(self._config.flows):
                tr_item = {"xpath": ixn_traffic_item[i]["xpath"]}
                if ixn_traffic_item[i].get("configElement") is None:
                    if flow.tx_rx.choice != "port":
                        raise Exception(
                            "Endpoints are not properly configured in IxNetwork"
                        )
                    # Generate() should have created configElement; if query
                    # still returns None, construct the xpath from the traffic
                    # item xpath so the second import can still proceed.
                    ti_xpath = ixn_traffic_item[i]["xpath"]
                    ce_xpaths = [{"xpath": "%s/configElement[1]" % ti_xpath}]
                else:
                    ce_xpaths = [
                        {"xpath": ce["xpath"]}
                        for ce in ixn_traffic_item[i]["configElement"]
                    ]
                tr_item["configElement"] = ce_xpaths
                self._configure_size(
                    tr_item["configElement"], flow.get("size", True)
                )
                self._configure_rate(
                    tr_item["configElement"], flow.get("rate", True)
                )
                self._configure_payload(
                    tr_item["configElement"], flow.get("payload", True)
                )
                # IxNetwork does not generate highLevelStream entries for VXLAN
                # traffic items. Until IxNetwork resolves this, default the
                # stream count to 1 when the key is absent.
                if "highLevelStream" not in ixn_traffic_item[i].keys():
                    hl_stream_count = 1
                else:
                    hl_stream_count = len(
                        ixn_traffic_item[i]["highLevelStream"]
                    )
                self._configure_duration(
                    tr_item["configElement"],
                    hl_stream_count,
                    flow.get("duration", True),
                )
                # tr_type = ixn_traffic_item[i]["trafficType"]
                if flow.tx_rx.choice == "device":
                    for ind, ce in enumerate(
                        ixn_traffic_item[i]["configElement"]
                    ):
                        stack = self._configure_packet(
                            ce["stack"],
                            self._flows_packet[i],
                            self._lag_flow_members(flow),
                            flow.name,
                        )
                        tr_item["configElement"][ind]["stack"] = stack
                elif flow.tx_rx.choice == "port" and self._flows_packet[i]:
                    # After Generate() the configElement has a default
                    # Ethernet-only stack.  Rebuild with the user's headers.
                    ti_xpath = ixn_traffic_item[i]["xpath"]
                    raw_ce = self.config_raw_stack(ti_xpath, self._flows_packet[i])
                    tr_item["configElement"][0]["stack"] = raw_ce[0]["stack"]

                metrics = flow.get("metrics")
                if metrics is not None and metrics.enable is True:
                    tr_item.update(
                        self._configure_tracking(ixn_traffic_item[i])
                    )
                    latency = metrics.get("latency")
                    if latency is not None and latency.enable is True:
                        self.flows_has_latency.append(flow.name)
                        self._process_latency(latency)
                    timestamps = metrics.get("timestamps")
                    if timestamps is True:
                        self.flows_has_timestamp.append(flow.name)
                    loss = metrics.get("loss")
                    if loss is True:
                        self.flows_has_loss.append(flow.name)
                tr_json["traffic"]["trafficItem"].append(tr_item)

            self._importconfig(tr_json)
            self._apply_device_srh_stacks()
            self._fix_srh_encapsulated_fields()

            self._configure_options()
            self._configure_latency()
            self._configure_frame_ordering()

    def _fix_srh_encapsulated_fields(self):
        """After importConfig, directly freeze TCP data_offset and UDP length
        for flows whose port-mode packet contains SRH-encapsulated inner stacks.

        IxNetwork does not reliably honor importConfig overrides for auto-computed
        length/offset fields in stacks behind an SRH encapsulation boundary.
        RestPy direct assignment bypasses the importConfig layer.
        """
        for i, flow in enumerate(self._config.flows):
            if not self._flows_packet[i]:
                continue
            inside_srh = False
            inner_fixes = {}  # stack_type_id -> (field_type_id_substr, str_value)
            for header in self._flows_packet[i]:
                hc = self._getUhdHeader(header.parent.choice)
                if hc == "ipv6_extension_header":
                    inside_srh = True
                    continue
                if inside_srh:
                    if hc == "tcp" and "tcp" not in inner_fixes:
                        inner_fixes["tcp"] = ("dataOffset", "5")
                    elif hc == "udp" and "udp" not in inner_fixes:
                        inner_fixes["udp"] = ("length", "8")
            if not inner_fixes:
                continue
            try:
                ti = self._api._ixnetwork.Traffic.TrafficItem.find(Name=flow.name)
                if not ti:
                    continue
                ce_list = ti.ConfigElement.find()
                if not ce_list:
                    continue
                for stack_type, (field_substr, value) in inner_fixes.items():
                    stacks = ce_list[0].Stack.find(StackTypeId=stack_type)
                    if not stacks:
                        continue
                    for f in stacks[0].Field.find():
                        if field_substr in (f.FieldTypeId or ""):
                            f.Auto = False
                            f.SingleValue = value
                            break
            except Exception as exc:
                self.logger.warning(
                    "SRH inner field fix failed for '%s': %s" % (flow.name, exc)
                )

    def _apply_device_srh_stacks(self):
        """Append SRH and inner payload stacks to device-based traffic items.

        Device-based traffic items in IxN have a fixed template structure
        (ethernet→ipv6→payloadProtocolType).  importConfig can update existing
        stack fields but silently ignores new stack-type aliases not in the
        template.  This method uses RestPy Stack.AppendProtocol() to insert
        SRH, inner IPv6, and inner TCP/UDP stacks after the outer IPv6, then
        sets each field directly via RestPy assignment.

        Must be called AFTER _importconfig() so the traffic items exist in IxN.
        The outer IPv6 fields (src, dst, next_header=43) are already set by
        importConfig; this method only adds the stacks that importConfig skipped.
        """
        ixn = self._api._ixnetwork
        _tmpl_cache = {}

        def get_tmpl_href(stack_type_id):
            if stack_type_id not in _tmpl_cache:
                pts = ixn.Traffic.ProtocolTemplate.find(
                    StackTypeId=stack_type_id
                )
                if not pts:
                    raise Exception(
                        "Protocol template not found: %s" % stack_type_id
                    )
                _tmpl_cache[stack_type_id] = pts[0].href
            return _tmpl_cache[stack_type_id]

        def find_and_set(stack, fid_substr, value):
            for f in stack.Field.find():
                if fid_substr in (f.FieldTypeId or ""):
                    f.Auto = False
                    f.SingleValue = str(value)
                    return True
            return False

        def set_inner_fields(stack, header, hc):
            _INNER_FIELDS = {
                "ipv6": [
                    ("src",         "srcIP"),
                    ("dst",         "dstIP"),
                    ("next_header", "nextHeader"),
                ],
                "tcp": [
                    ("src_port", "srcPort"),
                    ("dst_port", "dstPort"),
                ],
                "udp": [
                    ("src_port", "srcPort"),
                    ("dst_port", "dstPort"),
                ],
            }
            for attr_name, fid_suffix in _INNER_FIELDS.get(hc, []):
                try:
                    pat = getattr(header, attr_name, None)
                    if pat is None:
                        continue
                    choice = pat.get("choice") if hasattr(pat, "get") else None
                    if choice not in ("value", None):
                        continue
                    v = getattr(pat, "value", None)
                    if v is not None:
                        find_and_set(stack, fid_suffix, v)
                except Exception:
                    pass

        for i, flow in enumerate(self._config.flows):
            if flow.tx_rx.choice != "device":
                continue
            pkt = self._flows_packet[i]
            if not pkt:
                continue
            if not any(
                self._getUhdHeader(h.parent.choice) == "ipv6_extension_header"
                for h in pkt
            ):
                continue
            try:
                ti = ixn.Traffic.TrafficItem.find(Name=flow.name)
                if not ti:
                    continue
                ce = ti.ConfigElement.find()[0]

                outer_v6_found = False
                prev_stack = None

                for j, header in enumerate(pkt):
                    hc = self._getUhdHeader(header.parent.choice)

                    if hc == "ipv6" and not outer_v6_found:
                        outer_stacks = ce.Stack.find(StackTypeId="ipv6")
                        if outer_stacks:
                            prev_stack = outer_stacks[0]
                            # Re-apply outer IPv6 fields via RestPy so they
                            # survive any IxN endpoint auto-population on Apply.
                            set_inner_fields(prev_stack, header, "ipv6")
                        outer_v6_found = True
                        continue

                    if prev_stack is None:
                        continue

                    if hc == "ipv6_extension_header":
                        routing = header.routing
                        srh_type = (
                            "ipv6GSRHType4"
                            if routing.choice == "segment_routing_usid"
                            else "ipv6RoutingType4"
                        )
                        next_hdr = 59
                        if j + 1 < len(pkt):
                            nc = self._getUhdHeader(pkt[j + 1].parent.choice)
                            next_hdr = {"ipv4": 4, "ipv6": 41}.get(nc, 59)
                        srh_href = prev_stack.AppendProtocol(
                            Arg2=get_tmpl_href(srh_type)
                        )
                        if not srh_href:
                            continue
                        # Use the href returned by AppendProtocol to directly
                        # access the new stack; avoids find() ambiguity when
                        # importConfig may have already created an SRH stack.
                        srh_stack = ce.Stack.read(srh_href)
                        self._set_srh_restpy_fields(
                            srh_stack, header, srh_type, next_hdr
                        )
                        prev_stack = srh_stack

                    else:
                        ixn_type = self._HEADER_TO_TYPE.get(hc)
                        if ixn_type is None:
                            continue
                        inner_href = prev_stack.AppendProtocol(
                            Arg2=get_tmpl_href(ixn_type)
                        )
                        if not inner_href:
                            continue
                        new_stack = ce.Stack.read(inner_href)
                        set_inner_fields(new_stack, header, hc)
                        prev_stack = new_stack

            except Exception as exc:
                self.logger.warning(
                    "device SRH stack insert failed for '%s': %s"
                    % (flow.name, exc)
                )

    def _set_srh_restpy_fields(self, srh_stack, header, srh_type, next_header):
        """Set field values on a newly AppendProtocol-created SRH stack."""
        routing = header.routing
        is_usid = routing.choice == "segment_routing_usid"
        srh = (
            routing.segment_routing_usid if is_usid else routing.segment_routing
        )

        n_segs = len(list(srh.segment_list))
        tlv_units = 0 if is_usid else 8
        hdr_ext_len = n_segs * 2 + tlv_units

        def find_set(fid_substr, value):
            for f in srh_stack.Field.find():
                if fid_substr in (f.FieldTypeId or ""):
                    f.Auto = False
                    f.SingleValue = str(value)
                    return

        def pat_val(pat_obj):
            if pat_obj is None:
                return None
            choice = (
                pat_obj.get("choice") if hasattr(pat_obj, "get") else None
            )
            if choice not in ("value", None):
                return None
            return getattr(pat_obj, "value", None)

        # RestPy FieldTypeId omits the numeric index suffix used in importConfig
        # aliases (e.g., FieldTypeId is "segmentsLeft", not "segmentsLeft-4").
        find_set("nextHeader", next_header)
        find_set("hdrExtLen", hdr_ext_len)

        v = pat_val(srh.get("segments_left", True))
        if v is not None:
            find_set("segmentsLeft", v)

        v = pat_val(srh.get("last_entry", True))
        if v is not None:
            find_set("lastEntry", v)

        if not is_usid:
            flags = srh.get("flags", True)
            if flags is not None:
                v = pat_val(flags.get("protected", True))
                if v is not None:
                    find_set("pFlag", v)
                v = pat_val(flags.get("alert", True))
                if v is not None:
                    find_set("aFlag", v)

        v = pat_val(srh.get("tag", True))
        if v is not None:
            find_set("tag", v)

        if not is_usid:
            seg_fields = [
                f for f in srh_stack.Field.find()
                if "segmentList.ipv6SID" in (f.FieldTypeId or "")
            ]
            for k, seg in enumerate(srh.segment_list):
                if k >= len(seg_fields):
                    break
                v = pat_val(seg.get("segment", True))
                if v is not None:
                    seg_fields[k].OptionalEnabled = True
                    seg_fields[k].Auto = False
                    seg_fields[k].SingleValue = str(v)

    def _process_latency(self, latency):
        if self.latency_mode is None:
            if latency.mode is not None:
                self.latency_mode = latency.mode
            else:
                self.latency_mode = "store_forward"
        else:
            if latency.mode is not None and self.latency_mode != latency.mode:
                raise Exception("Latency mode needs to be same for all flows")

    def _configure_latency(self):
        ixn_latency = self._api._traffic.Statistics.Latency
        if self.latency_mode is not None:
            self.has_latency = True
            ixn_CpdpConvergence = self._api._traffic.Statistics.CpdpConvergence
            ixn_CpdpConvergence.Enabled = False
            ixn_latency.Enabled = True
            ixn_latency.Mode = TrafficItem._LATENCY[self.latency_mode]
        else:
            self.has_latency = False
            ixn_latency.Enabled = False

    def _configure_tracking(self, tr_item_json):
        """Set tracking options"""
        xpath = tr_item_json["xpath"]
        if tr_item_json.get("trafficType") == "raw":
            trackBy = ["trackingenabled0"]
        else:
            trackBy = ["trackingenabled0", "sourceDestPortPair0"]
        tracking = [{"xpath": "%s/tracking" % xpath, "trackBy": trackBy}]
        self.logger.debug("tracking : %s" % tracking)
        return {"tracking": tracking}
    
    # OTG Port.Options.frame_ordering_mode -> Traffic.FrameOrderingMode
    _FRAME_ORDERING_MODE = {
        "no_ordering": "none",
        "rfc2889": "RFC2889",
    }

    def _configure_frame_ordering(self):
        """Apply ``config.options.port_options`` transmit ordering / integrity
        knobs onto the global traffic options.

        OTG/snappi expresses these through ``Port.Options``:
          - ``data_integrity``      -> Traffic.Statistics.DataIntegrity
            (per-frame data integrity signature checking)
          - ``frame_ordering_mode`` -> Traffic.FrameOrderingMode and
            Traffic.EnableStreamOrdering (``rfc2889`` enables RFC 2889 stream
            ordering, ``no_ordering`` transmits frames unordered)
        """
        if self.isUhd is True:
            return
        options = self._config.get("options")
        if options is None:
            return
        port_options = options.get("port_options")
        if port_options is None:
            return
        traffic = self._api._traffic
        data_integrity = port_options.get("data_integrity")
        if data_integrity is not None:
            ixn_data_integrity = traffic.Statistics.DataIntegrity
            if ixn_data_integrity.Enabled != data_integrity:
                ixn_data_integrity.Enabled = data_integrity
        frame_ordering_mode = port_options.get("frame_ordering_mode")
        choice = "no_ordering"
        if frame_ordering_mode is not None and frame_ordering_mode.choice == "rfc2889":
            choice = "rfc2889"
        ixn_mode = TrafficItem._FRAME_ORDERING_MODE[choice]
        enable_ordering = choice == "rfc2889"
        if traffic.EnableStreamOrdering != enable_ordering:
            traffic.EnableStreamOrdering = enable_ordering
        if traffic.FrameOrderingMode != ixn_mode:
            traffic.FrameOrderingMode = ixn_mode

    def _configure_options(self):
        if self.isUhd is True:
            return
        enable_min_frame_size = False
        for flow in self._config.flows:
            if (
                len(flow.packet) == 1
                and flow.packet[0].parent.choice == "pfcpause"
            ):
                enable_min_frame_size = True
                break
            if flow.size.choice == "weight_pairs":
                enable_min_frame_size = True
                break
        if self._api._traffic.EnableMinFrameSize != enable_min_frame_size:
            self._api._traffic.EnableMinFrameSize = enable_min_frame_size

    # MacsecHw header metadata of the member ports of a LAG. IxNetwork
    # builds it with the stack, one level per member.
    _LAG_META_PREFIX = (
        "MacsecHw.header.lagMemberPortsMetadata.lagMemberPortMetadata."
    )

    @staticmethod
    def _stack_type(ixn_stack):
        return ixn_stack["xpath"].split(" = ")[-1].strip("']").split("-")[0]

    @staticmethod
    def _lag_meta_levels(ixn_stack):
        """The member port metadata fields of a MacsecHw stack, one dict
        {leaf name: field} per level, in level order. A level starts at its
        lagMemberPortId field."""
        prefix = TrafficItem._LAG_META_PREFIX
        levels = []
        for field in ixn_stack.get("field") or []:
            alias = field["xpath"].split(" = ")[-1].strip("']")
            if not alias.startswith(prefix):
                continue
            leaf = alias[len(prefix) :].rsplit("-", 1)[0]
            if leaf == "lagMemberPortId":
                levels.append({})
            if len(levels) > 0:
                levels[-1][leaf] = field
        return levels

    def _lag_flow_members(self, flow):
        """Member metadata for a macsec flow over a LAG with more than one
        member port, else None. A single member needs nothing: IxNetwork's
        own values are used."""
        lag = LagMacsec.flow_lag(self._config, flow)
        if lag is None:
            return None
        members = LagMacsec.member_flow_metadata(lag)
        return members if len(members) > 1 else None

    def _lag_member_fields(self, ixn_stack, members, flow_name):
        """Field values of the member port metadata, per level."""
        levels = self._lag_meta_levels(ixn_stack)
        if len(levels) != len(members):
            raise SnappiIxnException(
                500,
                "Flow %s: IxNetwork has %d lagMemberPortMetadata levels in "
                "the MacsecHw header, the LAG has %d macsec member ports"
                % (flow_name, len(levels), len(members)),
            )
        fields = []
        for level, member in zip(levels, members):
            for leaf, value in member.items():
                field = level.get(leaf)
                if field is None:
                    raise SnappiIxnException(
                        500,
                        "Flow %s: MacsecHw header has no %s field"
                        % (flow_name, leaf),
                    )
                fields.append(
                    {
                        "xpath": field["xpath"],
                        "valueType": "singleValue",
                        "singleValue": str(value),
                        "activeFieldChoice": False,
                        "auto": False,
                    }
                )
        return fields

    def _ensure_lag_member_levels(self, ixn_traffic_item):
        """Make the MacsecHw header of macsec flows over a multi member LAG
        have one metadata level per member. IxNetwork may already create
        them. When it has fewer, ask it to add levels (the field operation
        addLevel on the group's first field), then read the stacks again.
        _lag_member_fields fails clearly if the count is still wrong."""
        for i, flow in enumerate(self._config.flows):
            members = self._lag_flow_members(flow)
            if members is None:
                continue
            for ce in ixn_traffic_item[i].get("configElement") or []:
                stack = None
                for candidate in ce.get("stack") or []:
                    if self._stack_type(candidate) == "MacsecHw":
                        stack = candidate
                if stack is None:
                    raise SnappiIxnException(
                        500,
                        "Flow %s has a macsec header over a LAG, but "
                        "IxNetwork did not add a MacsecHw header. Check that "
                        "MACsec is running on the LAG" % flow.name,
                    )
                levels = self._lag_meta_levels(stack)
                if len(levels) == 0 or len(levels) >= len(members):
                    continue
                first = levels[0]["lagMemberPortId"]
                for _ in range(len(members) - len(levels)):
                    self._add_member_level(first, flow.name)
                ce["stack"] = self._select_stacks(ce["xpath"])

    def _add_member_level(self, field, flow_name):
        href = field.get("href")
        if href is None:
            raise SnappiIxnException(
                500,
                "Flow %s: cannot add a lagMemberPortMetadata level, the "
                "field has no href" % flow_name,
            )
        url = "%s/operations/addlevel" % href
        self._api._request("POST", url, {"arg1": href})

    def _select_stacks(self, ce_xpath):
        ixn = self._api.assistant._ixnetwork
        url, payload = self._get_search_payload(
            ce_xpath,
            "(?i)^(stack|field)$",
            ["displayName", "valueFormat"],
            [{"property": "name", "regex": ".*"}],
        )
        result = ixn._connection._execute(url, payload)
        return result[0].get("stack") or []

    def _configure_packet(
        self, ixn_stack, snappi_packet, lag_members=None, flow_name=None
    ):
        if len(snappi_packet) == 0:
            return
        stacks = []
        ce_path = ixn_stack[0]["xpath"].split(" = ")[0]
        snappi_stack_names = [head.parent.choice for head in snappi_packet]
        stack_names = []
        for stack in ixn_stack:
            name = stack["xpath"].split(" = ")[-1].strip("']").split("-")[0]
            if name == "fcs" or name == "icv":
                continue
            if self._TYPE_TO_HEADER.get(name) is None:
                msg = "%s snappi header is not mapped" % name
                raise SnappiIxnException("400", msg)
            stack_names.append(name)

        # Count how many of each choice appear in snappi_packet.  SRH flows can
        # have duplicate header types (outer IPv6 + inner IPv6); we must not
        # deduplicate them — each occurrence needs its own IxN stack entry.
        snappi_choice_cnt = {}
        for h in snappi_packet:
            c = h.parent.choice
            snappi_choice_cnt[c] = snappi_choice_cnt.get(c, 0) + 1
        existing_choice_cnt = {}
        for s in stack_names:
            existing_choice_cnt[s] = existing_choice_cnt.get(s, 0) + 1

        for index, header in enumerate(snappi_packet):
            choice = header.parent.choice
            need = snappi_choice_cnt.get(choice, 0)
            have = existing_choice_cnt.get(choice, 0)
            if have < need:
                if choice == "vlan":
                    stack_names.insert(index, choice)
                else:
                    stack_names.append(choice)
                existing_choice_cnt[choice] = have + 1

        # Walk the stacks IxNetwork has on the config element and fill each
        # one from the snappi header of the same choice.  There are three
        # cases per stack:
        #   1. "payloadProtocolType" and "MacsecHw": IxNetwork adds these to
        #      the flow itself (the latter over a hardware SecY).  snappi
        #      has no header for them, so they are appended untouched.
        #   2. the stack has a snappi header: it is configured from it.  An
        #      SRH header goes through the SRv6 handler, headers after an
        #      SRH are treated as raw traffic.
        #   3. IxNetwork has a stack that the flow did not ask for (a
        #      default one): it is appended with default values.
        # Which case a stack takes is logged at debug level.
        # Track which snappi_packet indices have been consumed so that duplicate
        # header types (e.g. two IPv6 headers) are matched in order.
        consumed = set()
        inside_srh = False
        self.logger.debug(
            "Flow stacks %s, snappi headers %s"
            % (stack_names, [h.parent.choice for h in snappi_packet])
        )
        for index, stack in enumerate(stack_names):
            ixn_header_name = self._HEADER_TO_TYPE.get(
                self._getUhdHeader(stack)
            )
            if ixn_header_name is None:
                msg = "%s ixia header is not mapped" % ixn_header_name
                raise SnappiIxnException("400", msg)
            index = "%s-%s" % (ixn_header_name, index + 1)
            xpath = "%s = '%s']" % (ce_path, index)
            if stack in ("payloadProtocolType", "MacsecHw"):
                self.logger.debug(
                    "Stack %s added by IxNetwork, appended as is" % stack
                )
                header = self._append_header(xpath, stacks)
                if stack == "MacsecHw" and lag_members is not None:
                    macsec_stack = [
                        s
                        for s in ixn_stack
                        if self._stack_type(s) == "MacsecHw"
                    ][0]
                    header["field"] = self._lag_member_fields(
                        macsec_stack, lag_members, flow_name
                    )
            elif stack in snappi_stack_names:
                # Find the first unconsumed snappi_packet entry with this choice
                pkt_hdr = None
                pkt_ind = None
                for j, h in enumerate(snappi_packet):
                    if h.parent.choice == stack and j not in consumed:
                        pkt_hdr = snappi_packet[j]
                        pkt_ind = j
                        consumed.add(j)
                        break
                if pkt_hdr is None:
                    self._append_header(xpath, stacks,
                                        getattr(snappi.FlowHeader(), stack))
                elif self._getUhdHeader(pkt_hdr.parent.choice) == "ipv6_extension_header":
                    # SRH: delegate to the same handler used for raw (port) flows
                    next_hdr = 59
                    if pkt_ind + 1 < len(snappi_packet):
                        nc = self._getUhdHeader(
                            snappi_packet[pkt_ind + 1].parent.choice
                        )
                        next_hdr = {"ipv4": 4, "ipv6": 41}.get(nc, 59)
                    self._configure_srv6_stack(
                        xpath, stacks, pkt_hdr, next_header=next_hdr
                    )
                    inside_srh = True
                else:
                    # Inner stacks after an SRH need raw-traffic field treatment
                    # so that auto-computed length/offset fields are forced.
                    self._append_header(
                        xpath, stacks, pkt_hdr,
                        is_raw_traffic=inside_srh,
                    )
            else:
                self.logger.debug(
                    "Stack %s is not in the flow, appended with defaults"
                    % stack
                )
                self._append_header(xpath, stacks,
                                    getattr(snappi.FlowHeader(), stack))
        return stacks

    def _append_header(
        self,
        xpath,
        stacks,
        snappi_header=None,
        insert_header=False,
        header_index=None,
        is_raw_traffic=False,
    ):
        
        if snappi_header is not None:
            field_map = getattr(
                self,
                "_%s"
                % (self._getUhdHeader(snappi_header.parent.choice).upper()),
            )
            stack_name = self._HEADER_TO_TYPE.get(
                self._getUhdHeader(snappi_header.parent.choice)
            )
            if stack_name is None:
                raise NotImplementedError(
                    "%s stack is not implemented" % snappi_header.parent.choice
                )
        header = {"xpath": xpath}
        if insert_header is True and header_index is not None:
            stacks.insert(header_index, header)
        else:
            stacks.append(header)
        if snappi_header is not None and field_map.get("order") is not None:
            fields = self._generate_fields(field_map, xpath)
            header["field"] = self._configure_stack_fields(
                fields, snappi_header, stacks, is_raw_traffic
            )
            header["field"] = (
                [] if header["field"] is None else header["field"]
            )
        return header

    def _generate_fields(self, field_map, xpath):
        fields = []
        for i, f in enumerate(field_map["order"]):
            if not isinstance(field_map[f], str):
                continue
            # xpath has been defined. This is needed in certain cases. e.g. ICMPv6
            if "-" in field_map[f]:
                fmap = field_map[f]
            else:
                fmap = "%s-%s" % (field_map[f], i + 1)
            fields.append({"xpath": "%s/field[@alias = '%s']" % (xpath, fmap)})
        return fields

    @property
    def isUhd(self):
        return "UHD" in self._api._ixnetwork.Globals.ProductVersion

    def _getUhdHeader(self, header=None):
        if self.isUhd is True and header == "ethernetpause":
            return header + "UHD"
        elif header == "ethernetpause":
            # This is to support 9.20 globalpause header
            if "globalPause" in self._getProtocolTemplatelist():
                return header + "UHD"
        return header

    def _getProtocolTemplatelist(self):
        filter = [{"property": "name", "regex": ".*"}]
        parent = "/traffic"
        child = "protocolTemplate"
        properties = ["displayName", "stackTypeId"]
        ixn = self._api.assistant._ixnetwork

        url, payload = self._get_search_payload(
            parent=parent, child=child, properties=properties, filters=filter
        )
        stack_ids = []
        result = ixn._connection._execute(url, payload)
        for item in result[0].get("protocolTemplate", []):
            stack_ids.append(item.get("stackTypeId"))
        return stack_ids

    def _configure_stack_fields(
        self, ixn_fields, snappi_header, stacks, is_raw_traffic=False
    ):
        fields = [{"xpath": f["xpath"]} for f in ixn_fields]
        field_names = [
            f["xpath"].split(" = ")[-1].strip("']").split("-")[0]
            for f in ixn_fields
        ]
        field_map = getattr(
            self,
            "_%s" % (self._getUhdHeader(snappi_header.parent.choice).upper()),
        )
        for field in snappi_header._TYPES:
            format_type = None
            try:
                val = field_map[field]
                if not isinstance(val, str):
                    val(
                        self,
                        fields,
                        field_names,
                        snappi_header,
                        field,
                        stacks,
                    )
                    continue
                ind = field_names.index(val)
            except Exception:
                continue
            format_type = field_map.get("convert_int_to_hex", [])
            format_type = "hex" if field in format_type else None
            auto_to_def = field_map.get("auto_to_default", [])
            auto_to_def = (
                True
                if field in auto_to_def and is_raw_traffic is True
                else False
            )
            field = snappi_header.get(field, True)
            self._config_field_pattern(
                snappi_field=field,
                field_json=fields[ind],
                format_type=format_type,
                auto_to_default=auto_to_def,
            )
        return fields

    def _config_field_pattern(
        self,
        snappi_field,
        field_json,
        format_type=None,
        active_field=False,
        auto_to_default=False,
    ):
        if snappi_field is None:
            return
        ixn_pattern = {
            "value": "singleValue",
            "values": "valueList",
            "increment": "increment",
            "decrement": "decrement",
            "auto": "auto",
            "generated": "auto",
            "custom": "singleValue",
        }

        def get_value(field_value):
            # if choice == "auto" and auto_to_default is False:
            #     return "auto"
            if format_type is None:
                return field_value
            if snappi_type == int and format_type == "hex":
                if isinstance(field_value, list):
                    field_value = ["{:x}".format(v) for v in field_value]
                else:
                    field_value = "{:x}".format(field_value)
            return field_value

        choice = snappi_field.get("choice")
        if choice is None:
            return
        snappi_type = None
        if "_TYPES" in dir(snappi_field):
            snappi_type = snappi_field._TYPES.get("value", {}).get("type")
        field_json["valueType"] = ixn_pattern[choice]

        if choice in ["value", "values", "auto"]:
            value = get_value(snappi_field.get(choice))
            if auto_to_default is True and choice == "auto":
                choice = "value"
                field_json["valueType"] = ixn_pattern[choice]
            field_json[ixn_pattern[choice]] = value

        if choice in ["increment", "decrement"]:
            obj = snappi_field.get(choice)
            field_json["startValue"] = get_value(obj.start)
            field_json["stepValue"] = get_value(obj.step)
            field_json["countValue"] = obj.count
        if choice == "generated":
            value = snappi_field.get(choice)
            if value == "good":
                choice = "auto"
            else:
                # For a bad checksum/CRC, disable auto-computation and inject
                # a fixed incorrect value so IxNetwork transmits a corrupt
                # field instead of computing the correct one.
                field_json["valueType"] = "singleValue"
                field_json["singleValue"] = "0001"
        if choice == "custom":
            value = snappi_field.get(choice)
            field_json[ixn_pattern[choice]] = value
        field_json["activeFieldChoice"] = active_field
        field_json["auto"] = True if choice == "auto" else False
        return

    def _set_default(self, ixn_field, field_choice):
        """We are setting all the field to default. Otherwise test
        is keeping the same value from previous run."""
        if ixn_field.ReadOnly:
            return

        if ixn_field.SupportsAuto:
            if ixn_field.Auto is not True:
                ixn_field.Auto = True
        else:
            ixn_field.update(
                Auto=False,
                ActiveFieldChoice=field_choice,
                ValueType="singleValue",
                SingleValue=ixn_field.DefaultValue,
            )

    def _configure_size(self, ce_dict, size):
        """Transform frameSize flows.size to
        /traffic/trafficItem[*]/configElement[*]/frameSize"""
        if size is None:
            return
        for ce in ce_dict:
            ce["frameSize"] = {"xpath": "%s/frameSize" % ce["xpath"]}
            # ixn_frame_size = ixn_stream.FrameSize
            # args = {}
            if size.choice == "fixed":
                ce["frameSize"]["type"] = "fixed"
                ce["frameSize"]["fixedSize"] = size.fixed
            elif size.choice == "increment":
                ce["frameSize"]["type"] = "increment"
                ce["frameSize"]["incrementFrom"] = size.increment.start
                ce["frameSize"]["incrementTo"] = size.increment.end
                ce["frameSize"]["incrementStep"] = size.increment.step
            elif size.choice == "weight_pairs":
                if size.weight_pairs.choice == "predefined":
                    ce["frameSize"]["type"] = "presetDistribution"
                    if size.weight_pairs.predefined == "ipv6_imix":
                        ce["frameSize"]["presetDistribution"] = "ipV6Imix"
                    elif size.weight_pairs.predefined == "standard_imix":
                        ce["frameSize"]["presetDistribution"] = "standardImix"
                    elif size.weight_pairs.predefined == "tcp_imix":
                        ce["frameSize"]["presetDistribution"] = "tcpImix"
                    elif size.weight_pairs.predefined == "ipsec_imix":
                        ce["frameSize"]["presetDistribution"] = "ipSecImix"
                    else:
                        ce["frameSize"][
                            "presetDistribution"
                        ] = size.weight_pairs.predefined
                elif size.weight_pairs.choice == "custom":
                    ce["frameSize"]["type"] = "weightedPairs"
                    ce["frameSize"]["weightedPairs"] = [
                        item
                        for t in size.weight_pairs.custom
                        for item in (t.size, t.weight)
                    ]
            else:
                print(
                    "Warning - We need to implement this %s choice"
                    % size.choice
                )
        return

    def _configure_rate(self, ce_dict, rate):
        """Transform frameRate flows.rate to
        /traffic/trafficItem[*]/configElement[*]/frameRate"""
        if rate is None:
            return
        # ixn_frame_rate = ixn_stream.FrameRate
        # args = {}
        for ce in ce_dict:
            ce["frameRate"] = {"xpath": "%s/frameRate" % ce["xpath"]}
            value = None
            if rate.choice == "percentage":
                ce["frameRate"]["type"] = "percentLineRate"
                value = rate.get("percentage", True)
            elif rate.choice == "pps":
                ce["frameRate"]["type"] = "framesPerSecond"
                value = rate.get("pps", True)
            else:
                ce["frameRate"]["type"] = "bitsPerSecond"
                ce["frameRate"]["bitRateUnitsType"] = (
                    TrafficItem._BIT_RATE_UNITS_TYPE[rate.choice]
                )
                value = rate.get(rate.choice)
            ce["frameRate"]["rate"] = value
        return
    
    def _configure_payload(self, ce_dict, payload):
        """Transform framePayload flows.payload to
        /traffic/trafficItem[*]/configElement[*]/framePayload"""
        if payload is None:
            return
        for ce in ce_dict:
            ce["framePayload"] = {"xpath": "%s/framePayload" % ce["xpath"]}
            if payload.choice == "fixed":
                ce["framePayload"]["type"] = "custom"
                ce["framePayload"]["customPattern"] = payload.fixed.pattern
                ce["framePayload"]["customRepeat"] = payload.fixed.repeat
            elif payload.choice == "increment_byte":
                ce["framePayload"]["type"] = "incrementByte"
            elif payload.choice == "decrement_byte":
                ce["framePayload"]["type"] = "decrementByte"
            elif payload.choice == "increment_word":
                ce["framePayload"]["type"] = "incrementWord"
            elif payload.choice == "decrement_word":
                ce["framePayload"]["type"] = "decrementWord"
            else:
                print(
                    "Warning - We need to implement this %s choice"
                    % payload.choice
                )
        return

    def _validate_integer_field(self, value, field_name):
        """Raise SnappiIxnException if value is a float (non-integer)."""
        if isinstance(value, float) and not value.is_integer():
            raise SnappiIxnException(
                400,
                "Application only accepts integer value for %s" % field_name,
            )

    def _configure_duration(self, ce_dict, hl_stream_count, duration):
        """Transform duration flows.duration to
        /traffic/trafficItem[*]/configElement[*]/TransmissionControl"""
        if duration is None:
            return
        # ixn_tx_control = ixn_stream.TransmissionControl
        # args = {}
        for ce in ce_dict:
            ce["transmissionControl"] = {
                "xpath": "%s/transmissionControl" % ce["xpath"]
            }
            if duration.choice == "continuous":
                ce["transmissionControl"]["type"] = "continuous"
                ce["transmissionControl"]["minGapBytes"] = (
                    duration.continuous.get("gap", True)
                )
                delay = duration.continuous.get("delay", True)
                value = delay.get(delay.choice, True)
                self._validate_integer_field(value, "continuous delay")
                unit = delay.choice
                if delay.choice == "microseconds":
                    value = value * 1000
                    unit = "nanoseconds"
                ce["transmissionControl"]["startDelay"] = value
                ce["transmissionControl"]["startDelayUnits"] = unit
            elif duration.choice == "fixed_packets":
                ce["transmissionControl"]["type"] = "fixedFrameCount"
                ce["transmissionControl"]["frameCount"] = (
                    duration.fixed_packets.get("packets", True)
                    / hl_stream_count
                )
                ce["transmissionControl"]["minGapBytes"] = (
                    duration.fixed_packets.get("gap", True)
                )
                delay = duration.fixed_packets.get("delay", True)
                value = delay.get(delay.choice, True)
                self._validate_integer_field(value, "fixed_packets delay")
                unit = delay.choice
                if delay.choice == "microseconds":
                    value = value * 1000
                    unit = "nanoseconds"
                ce["transmissionControl"]["startDelay"] = value
                ce["transmissionControl"]["startDelayUnits"] = unit
            elif duration.choice == "fixed_seconds":
                seconds_value = duration.fixed_seconds.get("seconds", True)
                self._validate_integer_field(seconds_value, "fixed_seconds duration")
                ce["transmissionControl"]["type"] = "fixedDuration"
                ce["transmissionControl"]["duration"] = seconds_value
                ce["transmissionControl"]["minGapBytes"] = (
                    duration.fixed_seconds.get("gap", True)
                )
                delay = duration.fixed_seconds.get("delay", True)
                value = delay.get(delay.choice, True)
                self._validate_integer_field(value, "fixed_seconds delay")
                unit = delay.choice
                if delay.choice == "microseconds":
                    value = value * 1000
                    unit = "nanoseconds"
                ce["transmissionControl"]["startDelay"] = value
                ce["transmissionControl"]["startDelayUnits"] = unit
            elif duration.choice == "burst":
                ce["transmissionControl"]["type"] = "custom"
                ce["transmissionControl"]["burstPacketCount"] = (
                    duration.burst.get("packets", True)
                )
                gap = duration.burst.get("gap", True)
                ce["transmissionControl"]["minGapBytes"] = gap
                ce["transmissionControl"]["enableInterBurstGap"] = (
                    True if gap > 0 else False
                )
                inter_burst_gap = duration.burst.get("inter_burst_gap", True)
                value = inter_burst_gap.get(inter_burst_gap.choice, True)
                unit = inter_burst_gap.choice
                if inter_burst_gap.choice == "microseconds":
                    value = value * 1000
                    unit = "nanoseconds"
                ce["transmissionControl"]["interBurstGap"] = value
                ce["transmissionControl"]["interBurstGapUnits"] = unit
                if duration.burst.get("bursts") is not None:
                    ce["transmissionControl"]["type"] = "burstFixedDuration"
                    ce["transmissionControl"][
                        "repeatBurst"
                    ] = duration.burst.bursts
        return

    def transmit(self, request):
        """Set flow transmit
        1) check set_protocol_state for device protocols
        2) If start then generate and apply traffic
        3) Execute requested transmit action (start|stop|pause|resume)
        """
        regex = ""
        flow_names = [flow.name for flow in self._api._config.flows]
        if request and request.flow_names:
            flow_names = request.flow_names
        if len(flow_names) == 1:
            regex = "^%s$" % self._api.special_char(flow_names)[0]
        elif len(flow_names) > 1:
            regex = "^(%s)$" % "|".join(self._api.special_char(flow_names))

        self.logger.debug(
            "These %s flows will go into %s state"
            % (flow_names, request.state)
        )
        if request.state == "start":
            ##This portion of code is to handle different stateful_traffic flow, currently only rocev2
            for device in self._api._config.devices:
                # Check if rocev2 exists in topology
                if device.get("rocev2") and self._api._config.get(
                    "stateful_flows"
                ):
                    ####### Create and Apply RoCEv2 Flow Groups here, as we have identified that RoCEv2 is present in Topology
                    self._api._traffic.AddRoCEv2FlowGroups()
                    rocev2_traffic = self._api._traffic.RoceV2Traffic.find(
                        Enabled=True
                    )
                    stateful_flow = None
                    options = None
                    if hasattr(self._api._config, "stateful_flows"):
                        stateful_flow = self._api._config.stateful_flows
                    if hasattr(self._api._config, "options"):
                        options = self._api._config.options
                    self._rocev2._configureTrafficParameters(
                        rocev2_traffic, stateful_flow, options
                    )
                    with Timer(self._api, "Flows generate/apply"):
                        self._api._traffic.Apply()
                    print("Starting Traffic")
                    self._api._traffic.Start()
                    break
            if len(self._api._topology.find()) > 0:
                glob_topo = self._api._globals.Topology.refresh()
                if glob_topo.Status == "notStarted":
                    raise Exception(
                        "Please start protocols using set_protocol_state "
                        "before start traffic"
                    )
            if len(self._api._traffic_item.find()) == 0:
                return
            self._api._traffic_item.find(State="^unapplied$")
            if len(self._api._traffic_item) > 0:
                with Timer(self._api, "Flows generate/apply"):
                    self._api._traffic_item.Generate()
                    self._api._traffic.Apply()
            self._api._traffic_item.find(State="^started$")
            if len(self._api._traffic_item) == 0:
                with Timer(self._api, "Flows clear statistics"):
                    # Clear only port/traffic stats. ClearStats also clears
                    # protocol stats (e.g. "Clear Stats LACP"), which can
                    # hang and block later actions such as route withdraw
                    # (ApplyOnTheFly).
                    self._api._ixnetwork.ClearPortsAndTrafficStats(
                        [
                            "waitForPortStatsRefresh",
                            "waitForTrafficStatsRefresh",
                        ]
                    )
            self._api.capture._start_capture()
        self._api._traffic_item.find(Name=regex)
        for device in self._api._config.devices:
            if (
                device.get("rocev2")
                and self._api._config.get("stateful_flows")
                and request.state == "stop"
            ):
                print("Stopping RoCEv2 Traffic")
                self._api._traffic.Stop()
                break
        if len(self._api._traffic_item) > 0:
            if request.state == "start":
                self._api._traffic_item.find(
                    Name=regex, Suspend=True, State="^started$"
                )
                if len(self._api._traffic_item) > 0:
                    with Timer(self._api, "Flows resume"):
                        self._api._traffic_item.PauseStatelessTraffic(False)
                self._api._traffic_item.find(Name=regex, State="^stopped$")
                if len(self._api._traffic_item) > 0:
                    with Timer(self._api, "Flows start"):
                        self._api._traffic_item.StartStatelessTrafficBlocking()
            elif request.state == "stop":
                self._api._traffic_item.find(Name=regex, State="^started$")
                if len(self._api._traffic_item) > 0:
                    with Timer(self._api, "Flows stop"):
                        self._api._traffic_item.StopStatelessTrafficBlocking()
            elif request.state == "pause":
                self._api._traffic_item.find(Name=regex, State="^started$")
                if len(self._api._traffic_item) > 0:
                    with Timer(self._api, "Flows pause"):
                        self._api._traffic_item.PauseStatelessTraffic(True)

    def _get_cell(self, row, internal_name, column_type=str):
        """Read a statistics cell. The lookup must happen here and not in the
        arguments of _set_result_value, otherwise a column that is missing
        from the view (e.g. Tx Bytes) raises before the numeric default
        in _set_result_value can apply."""
        try:
            return row[internal_name]
        except Exception:
            if column_type.__name__ in ["float", "int"]:
                return 0
            raise

    def _set_result_value(
        self, row, column_name, column_value, column_type=str
    ):
        if (
            len(self._column_names) > 0
            and column_name not in self._column_names
        ):
            return
        try:
            row[column_name] = column_type(column_value)
        except Exception:
            if column_type.__name__ in ["float", "int"]:
                row[column_name] = 0
            else:
                row[column_type] = column_value

    def _get_state(self, state):
        """IxNetwork traffic item states
        error, locked, started,
        startedWaitingForStats, startedWaitingForStreams, stopped,
        stoppedWaitingForStats, txStopWatchExpected, unapplied
        """
        started_states = [
            "txStopWatchExpected",
            "locked",
            "started",
            "startedWaitingForStats",
            "startedWaitingForStreams",
            "stoppedWaitingForStats",
        ]
        if state in started_states:
            return "started"
        else:
            return "stopped"

    def results(self, request):
        """Return flow results"""

        start_states = [
            "txStopWatchExpected",
            "locked",
            "started",
            "startedWaitingForStats",
            "startedWaitingForStreams",
            "stoppedWaitingForStats",
        ]
        # setup parameters
        self._column_names = request.get("metric_names")
        if self._column_names is None:
            self._column_names = []
        elif not isinstance(self._column_names, list):
            msg = "Invalid format of column_names passed {},\
                    expected list".format(
                self._column_names
            )
            raise Exception(msg)

        has_request_flow = True
        req_flow_names = request.get("flow_names")
        if req_flow_names is None or len(req_flow_names) == 0:
            req_flow_names = []
            has_request_flow = False
        if not isinstance(req_flow_names, list):
            msg = "Invalid format of flow_names passed {},\
                    expected list".format(
                req_flow_names
            )
            raise Exception(msg)
        req_flow_names = self._api.special_char(req_flow_names)
        # initialize result values
        self.logger.debug(
            "Fetching these column %s for flows %s"
            % (self._column_names, req_flow_names)
        )
        flow_names = []
        flow_rows = {}
        regfilter = {"property": "name", "regex": ".*"}
        if len(req_flow_names) > 0:
            regfilter["regex"] = "^(%s)$" % "|".join(req_flow_names)
        traffic_items = self._api.select_traffic_items(
            traffic_item_filters=[regfilter]
        )
        if len(traffic_items) == 0:
            raise Exception(
                "To fetch flow metrics at least Flow should configured"
            )
        for traffic_item in traffic_items.values():
            name = traffic_item["name"]
            track_by = traffic_item["tracking"][0]["trackBy"]
            # flow.
            if len(track_by) == 0 or "trackingenabled0" not in track_by:
                continue
            flow_names.append(name)
            for stream in traffic_item["highLevelStream"]:
                for rx_port_name in stream["rxPortNames"]:
                    flow_row = {}
                    self._set_result_value(
                        flow_row, "name", traffic_item["name"]
                    )
                    self._set_result_value(
                        flow_row,
                        "transmit",
                        self._get_state(traffic_item["state"]),
                    )
                    self._set_result_value(
                        flow_row, "port_tx", stream["txPortName"]
                    )
                    self._set_result_value(flow_row, "port_rx", rx_port_name)
                    # init all columns with corresponding zero-values so that
                    # the underlying dictionary contains all requested columns
                    # in an event of unwanted exceptions
                    for (
                        external_name,
                        _,
                        external_type,
                    ) in self._RESULT_COLUMNS:
                        self._set_result_value(
                            flow_row, external_name, 0, external_type
                        )
                    if self._api._flow_tracking:
                        flow_rows[
                            traffic_item["name"]
                            + stream["txPortName"]
                            + rx_port_name
                        ] = flow_row
                    else:
                        flow_rows[traffic_item["name"]] = flow_row

        if len(flow_names) == 0:
            msg = """
            To fetch flow metrics at least one flow shall have metric enabled
            """
            raise Exception(msg.strip())
        diff = set(req_flow_names).difference(flow_names)
        if len(diff) > 0 and has_request_flow is True:
            raise Exception(
                "Flow metrics is not enabled on flows {}".format(
                    "".join(list(diff))
                )
            )

        # IxNetwork creates the statistics views when traffic is first
        # applied. Until then no flow has sent anything, so the seeded rows
        # (zero counters, transmit "stopped") are the answer.
        if all(
            traffic_item["state"] == "unapplied"
            for traffic_item in traffic_items.values()
        ):
            return list(flow_rows.values())

        flow_count = len(flow_names)
        ixn_page = self._api._ixnetwork.Statistics.View.find(
            Caption="Flow Statistics"
        ).Page
        if ixn_page.PageSize < flow_count:
            ixn_page.PageSize = flow_count
        self.logger.debug("These are the current flow stats:")
        if self._api._flow_tracking:
            table = self._api.assistant.StatViewAssistant("Flow Statistics")
            for row in table.Rows:
                name = row["Traffic Item"]
                if (
                    len(flow_names) > 0
                    and row["Traffic Item"] not in flow_names
                ):
                    continue
                self.logger.debug(str(row))
                if (
                    row["Traffic Item"] + row["Tx Port"] + row["Rx Port"]
                    in flow_rows
                ):
                    flow_row = flow_rows[
                        row["Traffic Item"] + row["Tx Port"] + row["Rx Port"]
                    ]
                    if (
                        self._api._ixnetwork.Traffic.TrafficItem.find(
                            Name="^" + flow_row["name"] + "$"
                        ).State
                        in start_states
                    ):
                        flow_row["transmit"] = "started"
                    else:
                        flow_row["transmit"] = "stopped"
                    for (
                        external_name,
                        internal_name,
                        external_type,
                    ) in self._RESULT_COLUMNS:
                        # keep plugging values for next columns even if the
                        # current one raises exception
                        try:
                            self._set_result_value(
                                flow_row,
                                external_name,
                                self._get_cell(
                                    row, internal_name, external_type
                                ),
                                external_type,
                            )
                        except Exception as e:
                            self.logger.warning(
                                "Could not set result value for column "
                                "'%s': %s" % (external_name, e)
                            )
                    if name in self.flows_has_latency:
                        self._construct_latency(flow_row, row)
                    if name in self.flows_has_timestamp:
                        self._construct_timestamp(flow_row, row)
                    if name not in self.flows_has_loss:
                        flow_row.pop("loss")
        else:
            flow_stat = self._api.assistant.StatViewAssistant(
                "Traffic Item Statistics"
            )
            for row in flow_stat.Rows:
                name = row["Traffic Item"]
                if len(flow_names) > 0 and name not in flow_names:
                    continue
                self.logger.debug(str(row))
                if name in flow_rows:
                    flow_row = flow_rows[name]
                    try:
                        is_transmitting = (
                            float(row["Tx Frame Rate"]) > 0
                            or int(row["Tx Frames"]) == 0
                        )
                    except (TypeError, ValueError):
                        is_transmitting = False
                    if is_transmitting:
                        flow_row["transmit"] = "started"
                    else:
                        flow_row["transmit"] = "stopped"
                    for (
                        external_name,
                        internal_name,
                        external_type,
                    ) in self._RESULT_COLUMNS:
                        # keep plugging values for next columns even if the
                        # current one raises exception
                        try:
                            self._set_result_value(
                                flow_row,
                                external_name,
                                self._get_cell(
                                    row, internal_name, external_type
                                ),
                                external_type,
                            )
                        except Exception as e:
                            self.logger.warning(
                                "Could not set result value for column "
                                "'%s': %s" % (external_name, e)
                            )
                    if name in self.flows_has_latency:
                        self._construct_latency(flow_row, row)
                    if name in self.flows_has_timestamp:
                        self._construct_timestamp(flow_row, row)
                    if (
                        name not in self.flows_has_loss
                        and len(self.flows_has_loss) > 0
                    ):
                        flow_row.pop("loss")
        return list(flow_rows.values())

    def results_egress_only_tracking(self, request):
        """Return flow results"""

        # setup parameters
        req_port_names = request.get("port_names")
        if req_port_names is None or len(req_port_names) == 0:
            req_port_names = []
            for port_name in self.port_egress_only_tracking:
                req_port_names.append(port_name)
        if not isinstance(req_port_names, list):
            msg = "Invalid format of port names passed {},\
                    expected list".format(
                req_port_names
            )
            raise Exception(msg)
        req_port_names = self._api.special_char(req_port_names)
        if len(req_port_names) == 0:
            msg = "No port has egress only tracking configuration"
            raise Exception(msg)

        tagged_metrics = request.get("tagged_metrics")
        include_empty_metrics = tagged_metrics.get("include_empty_metrics")
        self._column_names = tagged_metrics.get("metric_names")

        if self._column_names is None:
            self._column_names = []
        elif not isinstance(self._column_names, list):
            msg = "Invalid format of column_names passed {},\
                    expected list".format(
                self._column_names
            )
            raise Exception(msg)

        # initialize result values
        self.logger.debug(
            "Fetching these columns %s for ports %s"
            % (self._column_names, req_port_names)
        )
        regfilter = {"property": "name", "regex": ".*"}

        traffic_items = self._api.select_traffic_items(
            traffic_item_filters=[regfilter]
        )
        if len(traffic_items) == 0:
            raise Exception(
                "To fetch flow metrics at least Flow should configured"
            )
        flow_names = []
        for traffic_item in traffic_items.values():
            name = traffic_item["name"]
            flow_names.append(name)

        if len(flow_names) == 0:
            msg = """
            To fetch flow metrics at least one flow shall have metric enabled
            """
            raise Exception(msg.strip())

        flow_count = len(flow_names)

        ixn_page = self._api._ixnetwork.Statistics.View.find(
            Caption="Flow Statistics"
        ).Page
        if ixn_page.PageSize < flow_count:
            ixn_page.PageSize = flow_count
        self.logger.debug("These are the current flow stats:")

        table = self._api.assistant.StatViewAssistant("Flow Statistics")
        flow_rows = {}
        for row in table.Rows:
            name = row["Traffic Item"]
            self.logger.debug(str(row))
            port_rx = row["Rx Port"]
            if (
                port_rx in req_port_names
                and self.port_egress_only_tracking[port_rx] is not None
            ):
                if (
                    include_empty_metrics is False
                    and int(row["Tx Frames"]) == 0
                    and int(row["Rx Frames"]) == 0
                ):
                    # skip empty row
                    continue
                result_flow_row = None
                tagged_metric_rows = []
                tagged_metric_row = {}
                tx_metric_row = {}

                skip_metric_tx = True
                if "tx_metrics" in self._column_names:
                    skip_metric_tx = False
                    tx_metric_row["port_tx"] = row["Tx Port"]

                # Rx metrics
                for (
                    external_name,
                    internal_name,
                    external_type,
                ) in self._RESULT_COLUMNS:
                    # assume it is not Rx metric
                    is_metric_rx = False
                    if "rx_" in external_name or "_rx" in external_name:
                        is_metric_rx = True
                    if len(self._column_names) > 0:
                        if is_metric_rx is True:
                            if external_name not in self._column_names:
                                # skip column if Rx metric is not requested
                                continue
                        elif skip_metric_tx is True:
                            # skip column if Tx metric is not requested
                            continue
                        elif external_name == "bytes_tx":
                            # skip column as it is not supported
                            continue

                    if is_metric_rx is True:
                        # it is Rx metric
                        result_flow_row = tagged_metric_row
                    elif skip_metric_tx is False:
                        # it is Tx metric. as it is not explicitly added in metric request list, add it now as it is needed
                        self._column_names.append(external_name)
                        result_flow_row = tx_metric_row

                    # keep plugging values for next columns even if the
                    # current one raises exception
                    try:
                        self._set_result_value(
                            result_flow_row,
                            external_name,
                            self._get_cell(
                                row, internal_name, external_type
                            ),
                            external_type,
                        )
                    except Exception as exception_err:
                        self.logger.warning(
                            "Could not set result value for column "
                            "'%s': %s" % (external_name, exception_err)
                        )
                if len(result_flow_row) > 0:
                    per_port_mt_dict_result = self.port_egress_only_tracking[
                        port_rx
                    ]
                    self._construct_pgid_tags(tagged_metric_row, row)
                    if per_port_mt_dict_result["enable_timestamps"] is True:
                        self._construct_timestamp(tagged_metric_row, row)
                    try:
                        flow_row = flow_rows[port_rx]
                    except KeyError:
                        flow_rows[port_rx] = {}
                        flow_row = flow_rows[port_rx]
                        flow_row["port_rx"] = port_rx
                        pass
                    tagged_metric_row["tx_metrics"] = tx_metric_row
                    tagged_metric_rows.append(tagged_metric_row)
                    flow_row["tagged_metrics"] = tagged_metric_rows

        return list(flow_rows.values())

    def _construct_latency(self, flow_row, row):
        if self.latency_mode == "store_forward":
            latency_map = TrafficItem._RESULT_LATENCY_STORE_FORWARD
        else:
            latency_map = TrafficItem._RESULT_LATENCY_CUT_THROUGH
        latency_result = {}
        for external_name, internal_name, external_type in latency_map:
            if internal_name not in row.Columns:
                raise Exception(
                    "Could not fetch column %s in latency metrics"
                    % internal_name
                )
            try:
                self._set_result_value(
                    latency_result,
                    external_name,
                    row[internal_name],
                    external_type,
                )
            except Exception as exception_err:
                self._api.warning(
                    "Could not fetch latency metrics: %s" % exception_err
                )
        if len(latency_result) > 0:
            flow_row["latency"] = latency_result

    def _construct_timestamp(self, flow_row, row):
        timestamp_result = {}
        for (
            external_name,
            internal_name,
            external_type,
        ) in TrafficItem._RESULT_TIMESTAMP:
            if internal_name not in row.Columns:
                raise Exception(
                    "Could not fetch column %s in timestamp metrics"
                    % internal_name
                )

            try:
                val = row[internal_name].split(":")
                mul = [3600, 60, 1]
                sv = sum(
                    [
                        int(float(v) * 10**9 + 0.1) * mul[i]
                        for i, v in enumerate(val)
                    ]
                )
                self._set_result_value(
                    timestamp_result, external_name, sv, external_type
                )
            except Exception as exception_err:
                self._api.warning(
                    "Could not fetch timestamp metrics: %s" % exception_err
                )
        if len(timestamp_result) > 0:
            flow_row["timestamps"] = timestamp_result

    def _construct_pgid_tags(self, tagged_metric_row, row):
        mt_result_rows = []
        port_rx = row["Rx Port"]

        internal_name = "PGID"
        if internal_name not in row.Columns:
            raise Exception(
                "Could not fetch column %s in timestamp metrics"
                % internal_name
            )
        try:
            val = int(row[internal_name])
            tags_length_total = 0
            per_port_mt_dict_result = self.port_egress_only_tracking[port_rx]
            mts = per_port_mt_dict_result["metric_tags"]
            for mt in mts:
                tags_length_total += int(mt["length"])

            tag_length_shifted = 0
            for mt in mts:
                tag_name = mt["name"]
                tag_length = mt["length"]
                tag_mask = (2**tag_length) - 1
                shift = tags_length_total - tag_length - tag_length_shifted
                try:
                    tag_val = val >> shift
                    # tag_val = 2
                except Exception as exception_shift_err:
                    pass
                tag_val = tag_val & tag_mask
                tag_length_shifted += tag_length
                mt_result_dict = {}
                mt_result_dict["name"] = tag_name
                mt_result_dict["value"] = hex(tag_val)
                mt_result_rows.append(mt_result_dict)
        except Exception as exception_err:
            self._api.warning(
                "Could not fetch tag metrics: %s" % exception_err
            )

        if len(mt_result_rows) > 0:
            tagged_metric_row["tags"] = mt_result_rows

    def update_flows(self, update_flows_config):
        """
        Update the flows with property size & rate
        """
        self._validate_update_flows_config(update_flows_config)
        properties = update_flows_config.property_names or ["size", "rate"]
        for flow in update_flows_config.flows:
            hl = self._api._ixnetwork.Traffic.TrafficItem.find(
                Name="^%s$" % re.escape(flow.name)
            ).HighLevelStream.find()
            if "size" in properties:
                self._update_size(hl, flow.size)
            if "rate" in properties:
                self._update_rate(hl, flow.rate)

    def _validate_update_flows_config(self, update_flows_config):
        errors = []
        for flow in update_flows_config.flows:
            if flow not in self._api._config.flows._items:
                errors.append(
                    "Adding a new flow {} is not allowed in update operation".format(
                        flow.name
                    )
                )
            else:
                for i_flow in self._api._initial_flows_config._items:
                    if i_flow.name == flow.name:
                        d1 = flow.serialize(flow.DICT)
                        d2 = i_flow.serialize(i_flow.DICT)
                        error = self._compare_property(d1, d2)
                        errors.extend(error)
        if errors:
            raise SnappiIxnException(400, "{}".format(("\n").join(errors)))

    def _compare_property(self, d1, d2):
        property_errors = []
        for key in d1.keys():
            if d1[key] != d2[key]:
                property_errors.append(key)
        property_errors = [
            property_err
            + " property update is not supported on flow {}".format(d1["name"])
            for property_err in property_errors
            if property_err not in ["rate", "size"]
        ]
        return property_errors

    def _update_size(self, ixn_hl_stream, size):
        if size.choice is not None:
            if size.choice != "fixed":
                raise SnappiIxnException(
                    400,
                    "Frame size update on a started flow is not supported for {} choice".format(
                        size.choice
                    ),
                )
            if ixn_hl_stream.FrameSize.FixedSize != size.fixed:
                ixn_hl_stream.FrameSize.FixedSize = size.fixed

    def _update_rate(self, ixn_hl_stream, rate):
        if rate.choice is None:
            return
        ixn_frame_rate = ixn_hl_stream.FrameRate
        args = {}
        value = None
        if rate.choice == "percentage":
            args["Type"] = "percentLineRate"
            value = rate.percentage
        elif rate.choice == "pps":
            args["Type"] = "framesPerSecond"
            value = rate.pps
        else:
            args["Type"] = "bitsPerSecond"
            args["BitRateUnitsType"] = TrafficItem._BIT_RATE_UNITS_TYPE[
                rate.choice
            ]
            value = getattr(rate, rate.choice)
        args["Rate"] = value
        self._update(ixn_frame_rate, **args)

    def _update(self, ixn_object, **kwargs):
        from ixnetwork_restpy.base import Base

        update = False
        for name, value in kwargs.items():
            if (
                isinstance(value, list)
                and len(value) > 0
                and isinstance(value[0], Base)
            ):
                value = [item.href for item in value]
            elif isinstance(value, Base):
                value = value.href
            if getattr(ixn_object, name) != value:
                update = True
        if update is True:
            ixn_object.update(**kwargs)

    def rocev2_flow_results(self, request):
        """Return RoCEv2 flow results"""
        # setup parameters
        qp = request.get("per_qp")
        self._column_names = qp.get("column_names")
        if self._column_names is None:
            self._column_names = []
        elif not isinstance(self._column_names, list):
            msg = "Invalid format of column_names passed {},\
                    expected list".format(
                self._column_names
            )
            raise Exception(msg)
        traffic_stat = self._api.assistant.StatViewAssistant(
            "RoCEv2 Flow Statistics"
        )
        flow_rows = {}
        for row in traffic_stat.Rows:
            flow_row = {}
            name = row["Flow Name"]
            self._set_result_value(flow_row, "flow_name", name)
            flow_rows[name] = flow_row
        for row in traffic_stat.Rows:
            name = row["Flow Name"]
            if name in flow_rows:
                flow_row = flow_rows[name]
                for (
                    external_name,
                    internal_name,
                    external_type,
                ) in self._RESULT_ROCEV2_COLUMNS:
                    # keep plugging values for next columns even if the
                    # current one raises exception
                    try:
                        self._set_result_value(
                            flow_row,
                            external_name,
                            self._get_cell(
                                row, internal_name, external_type
                            ),
                            external_type,
                        )
                    except Exception as e:
                        self.logger.warning(
                            "Could not set result value for column "
                            "'%s': %s" % (external_name, e)
                        )
        return list(flow_rows.values())

    def delete_configs(self, delete_flows_config):
        """
        Delete the flows with list of flow names
        """
        self._validate_delete_flows_config(delete_flows_config)

        # Stop traffic before deletion of flows
        start_states = [
            "txStopWatchExpected",
            "locked",
            "started",
            "startedWaitingForStats",
            "startedWaitingForStreams",
            "stoppedWaitingForStats",
        ]
        state = self._api._ixnetwork.Traffic.State
        if state in start_states:
            self._api._ixnetwork.Traffic.StopStatelessTrafficBlocking()

        for delcfg in delete_flows_config.config_delete_list:
            for flow in delcfg.flows:
                ti = self._api._ixnetwork.Traffic.TrafficItem.find(Name=flow)
                if len(self._api._ixnetwork.Traffic.TrafficItem.find()) > 1:
                    ti.remove()
                    self._api._ixnetwork.Traffic.TrafficItem.find().refresh()
                    self.traffic_index = self.traffic_index - 1
                else:
                    ti.remove()
                    self._api._ixnetwork.Traffic.TrafficItem.find().refresh()
                    self.traffic_index = 1

    def _validate_delete_flows_config(self, delete_flows_config):
        initial_flownames = []
        del_flow_name = []
        for i_flow in self._api._config.flows._items:
            initial_flownames.append(i_flow.name)
        errors = []
        for delcgfs in delete_flows_config.config_delete_list:
            for flow in delcgfs.flows:
                if flow not in initial_flownames:
                    errors.append(
                        "flow {} is not part of present configuration".format(
                            flow
                        )
                    )
                del_flow_name.append(flow)
        for i_flow in self._api._config.flows._items:
            if i_flow.name in del_flow_name:
                self._api._config.flows._items.remove(i_flow)
        if errors:
            raise SnappiIxnException(400, "{}".format(("\n").join(errors)))

    def append_configs(self, append_flows_config):
        """
        Append the flows with list of flow objects
        """
        for appcgfs in append_flows_config.config_append_list:
            self._validate_append_flows_config(appcgfs)

            # Stop traffic before appending flows
            start_states = [
                "txStopWatchExpected",
                "locked",
                "started",
                "startedWaitingForStats",
                "startedWaitingForStreams",
                "stoppedWaitingForStats",
            ]
            state = self._api._ixnetwork.Traffic.State
            if state in start_states:
                self._api._ixnetwork.Traffic.StopStatelessTrafficBlocking()
            ixn = self._api.assistant._ixnetwork
            myfilter = [{"property": "name", "regex": ".*"}]
            url, payload = self._get_search_payload(
                "/traffic",
                "(?i)^(trafficItem|egressOnlyTracking|configElement|frameRate"
                "|frameSize|framePayload|transmissionControl|stack|field|highLevelStream"
                "|tracking|transmissionDistribution)$",
                [
                    "name",
                    "trafficType",
                    "type",
                    "rate",
                    "duration",
                    "displayName",
                    "valueFormat",
                ],
                myfilter,
            )
            self.ixn_config = None
            tr = self._append_flows_config(appcgfs)
            imports = {}
            imports["traffic"] = tr
            self._importconfig(imports)
            ixn_traffic_item = ixn._connection._execute(url, payload)[0]
            index = self.traffic_index
            self.flows_has_latency = []
            self.flows_has_timestamp = []
            self.flows_has_loss = []
            self.latency_mode = None
            if ixn_traffic_item.get("trafficItem") is None:
                raise SnappiIxnException(
                    500,
                    "IxNetwork did not return a trafficItem after Generate(); "
                    "verify that traffic endpoints are correctly configured.",
                )
            ixn_traffic_item = ixn_traffic_item.get("trafficItem")
            tr_json = {"traffic": {"xpath": "/traffic", "trafficItem": []}}
            len_app_cfg = len(appcgfs) + 1
            for i, flow in enumerate(appcgfs):
                tr_item = {
                    "xpath": ixn_traffic_item[index - len_app_cfg + i]["xpath"]
                }
                if (
                    ixn_traffic_item[index - len_app_cfg + i].get(
                        "configElement"
                    )
                    is None
                ):
                    raise Exception(
                        "Endpoints are not properly configured in IxNetwork"
                    )
                ce_xpaths = [
                    {"xpath": ce["xpath"]}
                    for ce in ixn_traffic_item[index - len_app_cfg + i][
                        "configElement"
                    ]
                ]
                tr_item["configElement"] = ce_xpaths
                self._configure_size(
                    tr_item["configElement"], flow.get("size", True)
                )
                self._configure_rate(
                    tr_item["configElement"], flow.get("rate", True)
                )
                self._configure_payload(
                    tr_item["configElement"], flow.get("payload", True)
                )
                # IxNetwork does not generate highLevelStream entries for VXLAN
                # traffic items. Until IxNetwork resolves this, default the
                # stream count to 1 when the key is absent.
                if (
                    "highLevelStream"
                    not in ixn_traffic_item[index - len_app_cfg + i].keys()
                ):
                    hl_stream_count = 1
                else:
                    hl_stream_count = len(
                        ixn_traffic_item[index - len_app_cfg + i][
                            "highLevelStream"
                        ]
                    )
                self._configure_duration(
                    tr_item["configElement"],
                    hl_stream_count,
                    flow.get("duration", True),
                )
                # tr_type = ixn_traffic_item[i]["trafficType"]
                if flow.tx_rx.choice == "device":
                    for ind, ce in enumerate(
                        ixn_traffic_item[index - len_app_cfg + i][
                            "configElement"
                        ]
                    ):
                        stack = self._configure_packet(
                            ce["stack"],
                            self._flows_packet[index - len_app_cfg + i],
                        )
                        tr_item["configElement"][ind]["stack"] = stack

                metrics = flow.get("metrics")
                if metrics is not None and metrics.enable is True:
                    tr_item.update(
                        self._configure_tracking(
                            ixn_traffic_item[index - len_app_cfg + i]
                        )
                    )
                    latency = metrics.get("latency")
                    if latency is not None and latency.enable is True:
                        self.flows_has_latency.append(flow.name)
                        self._process_latency(latency)
                    timestamps = metrics.get("timestamps")
                    if timestamps is True:
                        self.flows_has_timestamp.append(flow.name)
                    loss = metrics.get("loss")
                    if loss is True:
                        self.flows_has_loss.append(flow.name)
                tr_json["traffic"]["trafficItem"].append(tr_item)

                self._importconfig(tr_json)

                self._configure_options()
                self._configure_latency()

    def _append_flows_config(self, appcgfs):
        config = self._config
        ports = self.get_ports_encap(config)
        devices = self.get_device_info(config)
        portId = 1
        portCount = len(config.ports)

        tr = {"xpath": "/traffic", "trafficItem": []}
        for index, flow in enumerate(appcgfs):
            flow_name = flow._properties.get("name")
            self.logger.debug("Creating Traffic Item %s" % flow_name)
            if flow_name is None:
                raise Exception("name shall not be null for flows")
            if flow._properties.get("tx_rx") is None:
                msg = (
                    "Please configure the flow endpoint"
                    "for flow indexed at %s" % index
                )
                raise Exception(msg)
            self._endpoint_validation(flow)
            if flow.tx_rx.choice is None:
                msg = "Flow endpoint needs to be either port or device"
                raise Exception(msg)

            tr_xpath = "/traffic/trafficItem[%d]" % self.traffic_index
            tr["trafficItem"].append(
                {
                    "xpath": tr_xpath,
                    "name": "%s" % flow.name,
                    "srcDestMesh": self._get_mesh_type(flow),
                    "biDirectional": self._get_bidirectional(flow),
                }
            )

            tr["trafficItem"][-1]["endpointSet"] = [
                {
                    "xpath": tr["trafficItem"][-1]["xpath"]
                    + "/endpointSet[1]",
                }
            ]
            if flow.tx_rx.choice == "port":
                tr_type = "raw"
                ep = getattr(flow.tx_rx, "port")
                tx_objs, rx_objs = self._get_port_endpoints(
                    ep, ports, flow.name
                )
                tr["trafficItem"][-1]["endpointSet"][0]["sources"] = [
                    o for o in tx_objs
                ]
                tr["trafficItem"][-1]["endpointSet"][0]["destinations"] = [
                    o for o in rx_objs
                ]
            else:
                ep = getattr(flow.tx_rx, "device")
                tr_type = devices[ep.tx_names[0]]["type"]
                source = []
                destinations = []
                scalable_sources = []
                scalable_destinations = []
                self._gen_dev_endpoint(
                    devices, portId, ep.tx_names, source, scalable_sources
                )
                if self._api._port_compaction:
                    portId = portId + 1
                else:
                    portId = 1
                if portId > portCount:
                    portId = 1
                self._gen_dev_endpoint(
                    devices, portId, ep.rx_names, destinations, scalable_destinations
                )
                if self._api._port_compaction:
                    portId = portId + 1
                else:
                    portId = 1
                if portId > portCount:
                    portId = 1
                if len(source) > 0:
                    tr["trafficItem"][-1]["endpointSet"][0]["sources"] = source
                if len(destinations) > 0:
                    tr["trafficItem"][-1]["endpointSet"][0][
                        "destinations"
                    ] = destinations
                if len(scalable_sources) > 0:
                    tr["trafficItem"][-1]["endpointSet"][0][
                        "scalableSources"
                    ] = scalable_sources
                if len(scalable_destinations) > 0:
                    tr["trafficItem"][-1]["endpointSet"][0][
                        "scalableDestinations"
                    ] = scalable_destinations

            tr["trafficItem"][-1]["trafficType"] = tr_type
            if tr_type == "raw":
                tr["trafficItem"][-1]["configElement"] = self.config_raw_stack(
                    tr_xpath, self._flows_packet[index]
                )
            self.traffic_index += 1
            self.logger.debug(
                "Flow %s converted to %s" % (flow_name, tr["trafficItem"][-1])
            )
        return tr

    def _validate_append_flows_config(self, append_flows_config):
        initial_flownames = []
        for i_flow in self._api._config.flows._items:
            initial_flownames.append(i_flow.name)
        errors = []
        for flow in append_flows_config:
            if flow.name in initial_flownames:
                errors.append(
                    "flow {} is already present in the configuration".format(
                        flow.name
                    )
                )
            else:
                self._api._config.flows._items.append(flow)

        if errors:
            raise SnappiIxnException(400, "{}".format(("\n").join(errors)))
