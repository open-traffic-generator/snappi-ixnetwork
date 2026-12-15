"""IGMPv2 / IGMPv3 packet header support for snappi-ixnetwork.

snappi (models >= 1.66) has the ``igmpv2`` and ``igmpv3`` flow headers and the IPv4
``options`` list, but the IxNetwork translation did not know them.

Phase A (scalar fields) uses the regular field maps in ``TrafficItem``
(``_IGMPV2``, ``_IGMPV3_MEMBERSHIP_QUERY``, ``_IGMPV3_MEMBERSHIP_REPORT``).

Phase B (this module, run through RestPy after the config import) does what a config import cannot:
    * repeat group records / sources (IxNetwork ``AddLevel`` / ``AddChildLevel``)
    * write per-record and per-source values
    * set the record / source counts (OTG "auto" == number of entries present)
    * enable the IPv4 Router Alert option

Limitations:
    * group record ``aux_data`` is not supported (``NotImplementedError``)
    * the IxNetwork IGMPv3 report template always carries the two octets of the auxiliary data fields of a group record,
      they cannot be switched off, so the IP payload is two bytes longer than the report
    * a flow that carries IGMP must not use flow tracking and must have a fixed frame size that holds the whole message,
      otherwise IxNetwork pads the frame and the IP / IGMP checksums are wrong
"""

import re

from snappi_ixnetwork.exceptions import SnappiIxnException

QUERY = "igmpv3_membership_query"
REPORT = "igmpv3_membership_report"

_JSON_TO_RESTPY = [
    ("auto", "Auto"),
    ("valueType", "ValueType"),
    ("singleValue", "SingleValue"),
    ("valueList", "ValueList"),
    ("startValue", "StartValue"),
    ("stepValue", "StepValue"),
    ("countValue", "CountValue"),
]


class _HeaderParent(object):
    """Stands in for the snappi ``Flow.Header`` of an expanded IGMPv3 message so the existing
    ``header.parent.choice`` lookups see a distinct choice per message type."""

    def __init__(self, choice, original):
        self.choice = choice
        self.original = original

    def __getattr__(self, name):
        return getattr(self.original, name)


class Igmp(object):
    """Helpers used by TrafficItem for the IGMP headers and IPv4 options."""

    @staticmethod
    def expand(head):
        """Turn a ``Flow.Igmpv3`` header into its membership query / report object, whose
        parent reports the choice ``igmpv3_membership_query`` / ``igmpv3_membership_report``.
        Any other header is returned untouched."""
        if head.parent.choice != "igmpv3":
            return head
        message = head.choice or "membership_query"
        inner = head.get(message, True)
        inner._parent = _HeaderParent("igmpv3_%s" % message, head.parent)
        return inner

    # ------------------------------------------------------------------ RestPy helpers
    @staticmethod
    def _apply(field, json_field):
        """Write a ``_config_field_pattern`` result onto a RestPy Field."""
        if json_field.get("auto") is True:
            field.Auto = True
            return
        for key, attr in _JSON_TO_RESTPY:
            if key in json_field:
                setattr(field, attr, json_field[key])

    @staticmethod
    def _set_pattern(traffic_item, field, pattern, hex_format=False):
        """Apply an OTG pattern to a RestPy field. Returns False when nothing was set."""
        if pattern is None or pattern.get("choice") is None:
            return False
        json_field = {}
        traffic_item._config_field_pattern(
            snappi_field=pattern,
            field_json=json_field,
            format_type="hex" if hex_format else None,
        )
        Igmp._apply(field, json_field)
        return True

    @staticmethod
    def _set_value(field, value):
        field.Auto = False
        field.ValueType = "singleValue"
        field.SingleValue = str(value)

    @staticmethod
    def _is_auto(pattern):
        return pattern is None or pattern.get("choice") in (None, "auto")

    @staticmethod
    def _stack(config_element, type_id):
        stacks = config_element.Stack.find(StackTypeId=type_id)
        if not stacks:
            raise SnappiIxnException(
                500,
                "IxNetwork stack %s was not created for the flow" % type_id,
            )
        return stacks[0]

    @staticmethod
    def _source_fields(stack, prefix=""):
        return [
            f
            for f in stack.Field.find()
            if f.FieldTypeId.endswith("multicastSources.multicastSource")
            and prefix in f.FieldTypeId
        ]

    # ------------------------------------------------------------------ post processing
    @classmethod
    def post_process(cls, traffic_item):
        """Run phase B for every flow that has an IGMPv3 message or IPv4 options."""
        ixn = traffic_item._api._ixnetwork
        for index, flow in enumerate(traffic_item._config.flows):
            packet = traffic_item._flows_packet[index]
            wanted = [
                h
                for h in packet
                if h.parent.choice in (QUERY, REPORT)
                or (h.parent.choice == "ipv4" and len(h.options) > 0)
            ]
            if not wanted:
                continue
            items = ixn.Traffic.TrafficItem.find(
                Name="^%s$" % re.escape(flow.name)
            )
            if not items:
                continue
            for config_element in items[0].ConfigElement.find():
                for header in wanted:
                    choice = header.parent.choice
                    if choice == QUERY:
                        cls._query(traffic_item, config_element, header)
                    elif choice == REPORT:
                        cls._report(traffic_item, config_element, header)
                    else:
                        cls._ipv4_options(config_element, header)

    @classmethod
    def _ipv4_options(cls, config_element, header):
        stack = cls._stack(config_element, "ipv4")
        for option in header.options:
            choice = option.get("choice")
            if choice == "router_alert":
                key = "option.routerAlert"
            elif choice == "end_of_options":
                key = "option.last"
            else:
                raise NotImplementedError(
                    "IPv4 option '%s' is not supported by snappi-ixnetwork"
                    % choice
                )
            fields = [f for f in stack.Field.find() if key in f.FieldTypeId]
            if not fields:
                raise SnappiIxnException(
                    500, "IPv4 option field %s not found in IxNetwork" % key
                )
            for field in fields:
                field.OptionalEnabled = True

    # ------------------------------------------------------------------ IGMPv3 query
    @classmethod
    def _query(cls, traffic_item, config_element, query):
        stack = cls._stack(config_element, "igmpv3MembershipQuery")
        sources = list(query.sources)
        cls._expand_sources(stack, len(sources), prefix="")
        fields = cls._source_fields(stack)
        if not sources:
            for field in fields:
                field.OptionalEnabled = False
        for field, source in zip(fields, sources):
            cls._set_pattern(traffic_item, field, source.get("address", True))
        count = query.get("number_of_sources", True)
        if not cls._is_auto(count):
            number = [
                f
                for f in stack.Field.find()
                if f.FieldTypeId.endswith("header.numberOfSources")
            ][0]
            cls._set_pattern(traffic_item, number, count)

    @classmethod
    def _expand_sources(cls, stack, wanted, prefix):
        """Make the stack hold ``wanted`` source fields (``prefix`` selects one group record)."""
        fields = cls._source_fields(stack, prefix)
        for _ in range(max(wanted - len(fields), 0)):
            cls._source_fields(stack, prefix)[0].AddChildLevel()

    # ------------------------------------------------------------------ IGMPv3 report
    @staticmethod
    def _split_report(stack):
        """Return (header_fields, [record, ...]) with each record
        ``{"fields": {name: Field}, "sources": [Field, ...]}`` in wire order.
        """
        head, records, current = [], [], None
        for field in stack.Field.find():
            fid = field.FieldTypeId
            if "groupRecords.groupRecord." not in fid:
                head.append(field)
                continue
            name = fid.split("groupRecord.")[-1]
            if name == "recordType":
                current = {"fields": {}, "sources": []}
                records.append(current)
            if name.startswith("multicastSources"):
                current["sources"].append(field)
            else:
                current["fields"][name] = field
        return head, records

    @classmethod
    def _report(cls, traffic_item, config_element, report):
        stack = cls._stack(config_element, "igmpv3MembershipReport")
        records = list(report.group_records)
        if not records:
            raise NotImplementedError(
                "an IGMPv3 membership_report needs at least one group record"
            )
        for record in records:
            if record.get("aux_data"):
                raise NotImplementedError(
                    "group record aux_data is not supported by snappi-ixnetwork"
                )

        _, existing = cls._split_report(stack)
        for _ in range(max(len(records) - len(existing), 0)):
            cls._split_report(stack)[1][0]["fields"]["recordType"].AddLevel()

        for number, record in enumerate(records):
            sources = list(record.sources)
            for _ in range(
                max(
                    len(sources)
                    - len(cls._split_report(stack)[1][number]["sources"]),
                    0,
                )
            ):
                cls._split_report(stack)[1][number]["sources"][
                    0
                ].AddChildLevel()

        head, parsed = cls._split_report(stack)
        # head: type, reserved, checksum, flags(reserved), number_of_group_records
        cls._set_pattern(
            traffic_item, head[3], report.get("flags", True), hex_format=True
        )

        for record, fields in zip(records, parsed):
            sources = list(record.sources)
            mapping = (
                ("record_type", "recordType", False),
                ("aux_data_length", "auxiliaryDataLength", False),
                ("multicast_address", "multicastAddress", False),
            )
            for name, key, hex_format in mapping:
                cls._set_pattern(
                    traffic_item,
                    fields["fields"][key],
                    record.get(name, True),
                    hex_format,
                )
            count = record.get("number_of_sources", True)
            if cls._is_auto(count):
                cls._set_value(
                    fields["fields"]["numberOfSources"], len(sources)
                )
            else:
                cls._set_pattern(
                    traffic_item, fields["fields"]["numberOfSources"], count
                )
            if not sources:
                for field in fields["sources"]:
                    field.OptionalEnabled = False
            for field, source in zip(fields["sources"], sources):
                cls._set_pattern(
                    traffic_item, field, source.get("address", True)
                )
