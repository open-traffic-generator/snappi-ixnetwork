"""Unit tests of the IGMP translation, no IxNetwork API server needed (see
ixn_fakes.py)."""

import pytest
import snappi

from ixn_fakes import FakeField, FakeStack, new_flow, run_post_process
from mock import MagicMock
from snappi_ixnetwork.igmp import Igmp
from snappi_ixnetwork.trafficitem import TrafficItem

REPORT_HEADER = ["type", "reserved", "checksum", "reserved-4", "records"]
REPORT_RECORD = [
    "recordType",
    "auxiliaryDataLength",
    "numberOfSources",
    "multicastAddress",
]


class FakeReportStack(FakeStack):
    """IGMPv3 membership report: header fields, then group records, each
    with its sources and its auxiliary data field."""

    def __init__(self):
        super(FakeReportStack, self).__init__("igmpv3MembershipReport")
        prefix = "igmpv3MembershipReport.header."
        self._header = [FakeField(self, prefix + n) for n in REPORT_HEADER]
        self._records = []
        self._new_record()

    def _new_record(self):
        prefix = "igmpv3MembershipReport.header.groupRecords.groupRecord."
        record = {"fields": {}, "sources": []}
        for name in REPORT_RECORD:
            record["fields"][name] = FakeField(self, prefix + name)
        record["sources"].append(self._new_source(record))
        record["aux"] = FakeField(self, prefix + "auxiliaryData.auxiliaryData")
        self._records.append(record)

    def _new_source(self, record):
        prefix = "igmpv3MembershipReport.header.groupRecords.groupRecord."
        return FakeField(
            self, prefix + "multicastSources.multicastSource", record
        )

    def fields(self):
        result = list(self._header)
        for record in self._records:
            result.extend(record["fields"].values())
            result.extend(record["sources"])
            result.append(record["aux"])
        return result

    def add_level(self, field):
        self._new_record()

    def add_child_level(self, field):
        field.owner["sources"].append(self._new_source(field.owner))

    def records(self):
        return self._records


class FakeQueryStack(FakeStack):
    def __init__(self):
        super(FakeQueryStack, self).__init__("igmpv3MembershipQuery")
        prefix = "igmpv3MembershipQuery.header."
        self._header = [
            FakeField(self, prefix + n) for n in ("type", "numberOfSources")
        ]
        self.sources = [self._new_source()]

    def _new_source(self):
        return FakeField(
            self,
            "igmpv3MembershipQuery.header.multicastSources.multicastSource",
        )

    def fields(self):
        return self._header + self.sources

    def add_level(self, field):
        raise AssertionError("a query has no level")

    def add_child_level(self, field):
        self.sources.append(self._new_source())


class FakeIpv4Stack(FakeStack):
    def __init__(self):
        super(FakeIpv4Stack, self).__init__("ipv4")
        prefix = "ipv4.header.options.routerAlertOption.option."
        self._fields = [
            FakeField(self, prefix + "routerAlert"),
            FakeField(self, prefix + "last"),
        ]
        for field in self._fields:
            field.OptionalEnabled = False

    def fields(self):
        return self._fields


def add_igmpv3(flow, choice):
    igmp = flow.packet.igmpv3()[-1]
    igmp.choice = choice
    return igmp


def igmp_flow():
    config = snappi.Api().config()
    flow = new_flow(config)
    flow.packet.ethernet().ipv4()
    return config, flow


def post_process(config, *stacks):
    return run_post_process(Igmp.post_process, config, *stacks)


def test_expand_igmpv3_choices():
    config, flow = igmp_flow()
    add_igmpv3(flow, "membership_report")
    add_igmpv3(flow, "membership_query")

    traffic_item = TrafficItem(MagicMock())
    traffic_item.copy_flow_packet(config)
    choices = [h.parent.choice for h in traffic_item._flows_packet[0]]
    assert choices == [
        "ethernet",
        "ipv4",
        "igmpv3_membership_report",
        "igmpv3_membership_query",
    ]


def test_expand_leaves_other_headers():
    config, flow = igmp_flow()
    flow.packet.igmpv2()

    traffic_item = TrafficItem(MagicMock())
    traffic_item.copy_flow_packet(config)
    choices = [h.parent.choice for h in traffic_item._flows_packet[0]]
    assert choices == ["ethernet", "ipv4", "igmpv2"]


def test_report_group_records_and_sources():
    config, flow = igmp_flow()
    report = add_igmpv3(flow, "membership_report").membership_report
    first = report.group_records.add()
    first.record_type.value = 5
    first.multicast_address.value = "232.1.1.1"
    first.sources.add().address.value = "10.0.0.1"
    first.sources.add().address.value = "10.0.0.2"
    second = report.group_records.add()
    second.record_type.value = 6
    second.multicast_address.value = "232.1.1.2"
    report.flags.value = 3

    stack = FakeReportStack()
    post_process(config, stack)

    records = stack.records()
    assert len(records) == 2
    assert [len(r["sources"]) for r in records] == [2, 1]
    assert records[0]["fields"]["recordType"].SingleValue == 5
    assert records[0]["fields"]["multicastAddress"].SingleValue == "232.1.1.1"
    assert records[1]["fields"]["multicastAddress"].SingleValue == "232.1.1.2"
    assert [f.SingleValue for f in records[0]["sources"]] == [
        "10.0.0.1",
        "10.0.0.2",
    ]
    # "auto" source counts follow the entries present
    assert records[0]["fields"]["numberOfSources"].SingleValue == "2"
    assert records[1]["fields"]["numberOfSources"].SingleValue == "0"
    # a record without sources does not carry the source field
    assert [f.OptionalEnabled for f in records[1]["sources"]] == [False]
    assert stack.fields()[3].SingleValue == "3"


def test_report_explicit_source_count():
    config, flow = igmp_flow()
    report = add_igmpv3(flow, "membership_report").membership_report
    record = report.group_records.add()
    record.number_of_sources.value = 7
    record.sources.add().address.value = "10.0.0.1"

    stack = FakeReportStack()
    post_process(config, stack)
    count = stack.records()[0]["fields"]["numberOfSources"]
    assert count.SingleValue == 7


def test_report_requires_a_group_record():
    config, flow = igmp_flow()
    add_igmpv3(flow, "membership_report")
    with pytest.raises(NotImplementedError):
        post_process(config, FakeReportStack())


def test_report_aux_data_is_rejected():
    config, flow = igmp_flow()
    report = add_igmpv3(flow, "membership_report").membership_report
    report.group_records.add().aux_data = "aabb"
    with pytest.raises(NotImplementedError):
        post_process(config, FakeReportStack())


def test_query_sources():
    config, flow = igmp_flow()
    query = add_igmpv3(flow, "membership_query").membership_query
    query.group_address.value = "232.1.1.1"
    for address in ("10.0.0.1", "10.0.0.2", "10.0.0.3"):
        query.sources.add().address.value = address

    stack = FakeQueryStack()
    post_process(config, stack)
    assert [f.SingleValue for f in stack.sources] == [
        "10.0.0.1",
        "10.0.0.2",
        "10.0.0.3",
    ]


def test_query_without_sources_disables_the_source_field():
    config, flow = igmp_flow()
    add_igmpv3(flow, "membership_query")
    stack = FakeQueryStack()
    post_process(config, stack)
    assert [f.OptionalEnabled for f in stack.sources] == [False]


def test_ipv4_router_alert_option():
    config, flow = igmp_flow()
    option = flow.packet[1].options.add()
    option.choice = option.ROUTER_ALERT
    flow.packet.igmpv2()

    stack = FakeIpv4Stack()
    post_process(config, stack)
    enabled = {
        f.FieldTypeId.split(".")[-1]: f.OptionalEnabled for f in stack.fields()
    }
    assert enabled == {"routerAlert": True, "last": False}
