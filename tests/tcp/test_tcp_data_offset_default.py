"""Test for snappi-ixnetwork issue #718 (default TCP data_offset).

https://github.com/open-traffic-generator/snappi-ixnetwork/issues/718

A raw Ethernet/IPv4/TCP flow is built WITHOUT setting tcp.data_offset. The
bug made snappi-ixnetwork push tcp.header.dataOffset as a fixed 0 with auto
off, producing a malformed TCP header (a capture showed data offset 0). The
fix leaves the field on IxNetwork auto-compute when the user did not set it,
so IxNetwork derives the correct value (5 for a 20-byte header), matching
ixia-c.

Two tests cover it (the wire one is marked e2e so CI skips it):
  1. IxNetwork config: read tcp.header.dataOffset back after set_config. The
     #718 defect is ValueType=singleValue, SingleValue=0, Auto=False; the fix
     makes it Auto=True (auto-compute) -- or an explicit value >= 5.
  2. Wire: traffic runs back-to-back, the rx capture is parsed, and the TCP
     data offset on the wire must be 5. Fetching a capture waits ~90s for it
     to become ready (library behavior), so this test is slow, and it requires
     the back-to-back link to be up.

An explicitly set tcp.data_offset is still honoured unchanged; the fix in
_configure_stack_fields scopes the auto branch to unset fields only.
"""


import pytest


def _read_tcp_data_offset_field(api, flow_name):
    """Read tcp.header.dataOffset back from IxNetwork after set_config.

    Returns ``{"value_type", "single_value", "auto"}`` for the TCP
    data-offset field, or ``None`` if it could not be read, and prints them.
    ``ValueType=singleValue SingleValue=0 Auto=False`` is the #718 defect;
    ``Auto=True`` (auto-compute) or a value of 5 is correct.
    """
    try:
        ixn = api._ixnetwork
        ti = ixn.Traffic.TrafficItem.find(Name=flow_name)
        if not ti:
            return None
        ce = ti.ConfigElement.find()
        if not ce:
            return None
        stacks = ce.Stack.find(StackTypeId="tcp")
        if not stacks:
            return None
        for f in stacks[0].Field.find():
            if "dataOffset" in (f.FieldTypeId or ""):
                info = {
                    "value_type": f.ValueType,
                    "single_value": f.SingleValue,
                    "auto": f.Auto,
                }
                print(
                    "  [ixn-diag] tcp.header.dataOffset -> "
                    "ValueType=%s SingleValue=%s Auto=%s"
                    % (
                        info["value_type"],
                        info["single_value"],
                        info["auto"],
                    )
                )
                return info
    except Exception as exc:
        print("  [ixn-diag] could not read dataOffset field: %s" % exc)
    return None


def _first_tcp_data_offset(frames):
    """Return the TCP data offset (in 32-bit words) of the first IPv4/TCP
    frame in ``frames``, or ``None`` if none is found.

    ``frames`` is a list of frames, each a list of byte ints, as returned by
    ``utils.get_all_captures``.
    """
    for frame in frames:
        buf = bytes(frame)
        if len(buf) < 14:
            continue
        eth_type = (buf[12] << 8) | buf[13]
        l2 = 14
        # skip a single VLAN tag if present
        if eth_type == 0x8100:
            if len(buf) < 18:
                continue
            eth_type = (buf[16] << 8) | buf[17]
            l2 = 18
        if eth_type != 0x0800:  # IPv4
            continue
        if len(buf) < l2 + 20:
            continue
        if buf[l2 + 9] != 6:  # IPv4 protocol == TCP
            continue
        ihl = (buf[l2] & 0x0F) * 4  # IPv4 header length in bytes
        tcp_off = l2 + ihl
        if len(buf) < tcp_off + 13:
            continue
        # data offset is the high nibble of the 13th TCP byte (offset 12)
        return buf[tcp_off + 12] >> 4
    return None


def _tx_done(api, utils, packets):
    """True once every flow has transmitted at least ``packets`` frames."""
    _, flow_results = utils.get_all_stats(api, print_output=False)
    if not flow_results:
        return False
    return all(f.frames_tx >= packets for f in flow_results)


def _build_flow(config, packets=100, size=128):
    """eth/ipv4/tcp flow with tcp.data_offset deliberately NOT set."""
    flow = config.flows[0]
    flow.packet.ethernet().ipv4().tcp()
    eth = flow.packet[0]
    ipv4 = flow.packet[1]
    tcp = flow.packet[2]
    eth.src.value = "00:0c:29:1d:10:67"
    eth.dst.value = "00:0c:29:1d:10:71"
    ipv4.src.value = "10.10.10.1"
    ipv4.dst.value = "10.10.10.2"
    tcp.src_port.value = 3000
    tcp.dst_port.value = 4000
    # tcp.data_offset is deliberately NOT set (the bug trigger)
    flow.duration.fixed_packets.packets = packets
    flow.size.fixed = size
    flow.rate.percentage = 10
    flow.metrics.enable = True
    return flow


def _assert_not_fixed_zero(field):
    assert field is not None, (
        "could not read tcp.header.dataOffset back from IxNetwork"
    )
    try:
        sv_int = int(field["single_value"])
    except (TypeError, ValueError):
        sv_int = None
    is_fixed_zero = (not field["auto"]) and sv_int == 0
    assert not is_fixed_zero, (
        "issue #718: snappi-ixnetwork pushed tcp.header.dataOffset as a "
        "fixed 0 with auto off (ValueType=%s SingleValue=%s Auto=%s); the "
        "TCP header is malformed. Expected IxNetwork auto or a value of 5."
        % (field["value_type"], field["single_value"], field["auto"])
    )
    assert field["auto"] or (sv_int is not None and sv_int >= 5), (
        "issue #718: expected tcp.header.dataOffset on IxNetwork auto "
        "(Auto=True) or a value >= 5, got ValueType=%s SingleValue=%s Auto=%s"
        % (field["value_type"], field["single_value"], field["auto"])
    )


def test_tcp_data_offset_default(api, b2b_raw_config):
    """eth/ipv4/tcp flow with data_offset unset -> dataOffset not a fixed 0.

    Fast config-only check (runs in CI): after set_config, tcp.header.dataOffset
    must be on IxNetwork auto-compute (or an explicit value >= 5), not a fixed 0.
    """
    flow = _build_flow(b2b_raw_config)
    api.set_config(b2b_raw_config)
    _assert_not_fixed_zero(_read_tcp_data_offset_field(api, flow.name))


@pytest.mark.e2e
def test_tcp_data_offset_default_wire(api, b2b_raw_config, utils):
    """Same flow; the captured TCP frame must carry data offset 5.

    Slow hardware check (~90s capture wait, needs the b2b link up), so it is
    marked e2e and skipped by CI (-m "not e2e ...").
    """
    packets = 100
    flow = _build_flow(b2b_raw_config, packets=packets)

    utils.start_traffic(api, b2b_raw_config)
    field = _read_tcp_data_offset_field(api, flow.name)
    utils.wait_for(
        lambda: _tx_done(api, utils, packets),
        "all configured packets to be transmitted",
        timeout_seconds=20,
    )
    utils.stop_traffic(api, b2b_raw_config)
    captures = utils.get_all_captures(api, b2b_raw_config)
    rx_name = b2b_raw_config.ports[1].name
    data_offset = _first_tcp_data_offset(captures.get(rx_name, []))

    print(
        "\n  issue #718 wire data offset: %s (expect 5); IxNetwork field: %s"
        % (data_offset if data_offset is not None else "n/a", field)
    )

    _assert_not_fixed_zero(field)
    assert data_offset is not None, (
        "issue #718: no IPv4/TCP frame captured on port %s; cannot verify "
        "the wire data offset (is the back-to-back link up?)" % rx_name
    )
    assert data_offset == 5, (
        "issue #718: captured TCP data offset is %d (expected 5 for a "
        "20-byte TCP header)" % data_offset
    )
