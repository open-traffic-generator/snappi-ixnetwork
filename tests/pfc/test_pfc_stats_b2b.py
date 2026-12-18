def test_pfc_stats_b2b(api, settings, utils):
    """
    Validate the per-priority-group PFC receive counters now exposed on the
    port metrics (port_metric.pfc.priority_groups[].frames_rx).

    Setup (back-to-back),
    - both ports run IEEE 802.1Qbb (data center mode) so the pause-transmitting
      port (rx) does not raise a "not in data center mode" warning. Only the tx
      port (which receives the pause frames) enables priorities 3 and 4
      (enabled_pfc_priorities); with the default pfc_class_N = N mapping they
      belong to groups 3 and 4. rx enables no priorities, so only tx reports
      PFC groups.
    Traffic,
    - 2 raw IPv4 data flows tx -> rx (priority queue 3 and 0), each sending a
      fixed number of frames
    - 1 raw PFC pause flow rx -> tx that enables only priorities 3 and 4 with
      zero pause quanta (released immediately, so the data flows are never
      actually blocked)
    Validate,
    - the data flows are delivered (frames_tx == frames_rx == packets) and the
      pause flow is transmitted (frames_tx == pause_packets)
    - the tx port reports PFC groups 3 and 4, each with
      frames_rx == pause_packets
    - the rx port reports no PFC groups (it enables no priorities)
    """

    size = 128
    packets = 1000
    pause_packets = 100
    lossless_priorities = [3, 4]

    config = api.config()

    tx, rx = config.ports.port(name="tx", location=settings.ports[0]).port(
        name="rx", location=settings.ports[1]
    )

    for port in (tx, rx):
        l1 = config.layer1.layer1(
            name="%s_l1" % port.name,
            port_names=[port.name],
            speed=settings.speed,
            media=settings.media,
        )[-1]
        # Both ports run IEEE 802.1Qbb (data center mode) so the port that
        # transmits the PFC pause flow (rx) does not raise a "not in data
        # center mode" warning. PFC receive counters are validated on tx (the
        # port that receives the pause frames): tx enables the lossless
        # priorities, which with the default pfc_class_N = N mapping land in
        # groups 3 and 4, so tx reports those two groups. rx enables no
        # priorities, so it reports no PFC groups (it only sends pause frames).
        l1.flow_control.choice = l1.flow_control.IEEE_802_1QBB
        qbb = l1.flow_control.ieee_802_1qbb
        qbb.enabled_pfc_priorities = (
            lossless_priorities if port is tx else []
        )
    config.options.port_options.location_preemption = True

    for priority in (3, 0):
        f = config.flows.flow(name="data_p%d" % priority)[-1]
        f.tx_rx.port.tx_name = tx.name
        f.tx_rx.port.rx_name = rx.name
        eth = f.packet.ethernet()[-1]
        eth.src.value = "00:CD:DC:CD:DC:CD"
        eth.dst.value = "00:AB:BC:AB:BC:AB"
        eth.pfc_queue.value = priority
        ipv4 = f.packet.ipv4()[-1]
        ipv4.src.value = "1.1.1.2"
        ipv4.dst.value = "1.1.1.1"
        ipv4.priority.dscp.phb.value = priority * 8
        f.duration.fixed_packets.packets = packets
        f.size.fixed = size
        f.rate.percentage = 10
        f.metrics.enable = True

    # PFC pause flow rx -> tx. Only the lossless priorities are enabled in the
    # priority-enable vector, with zero pause quanta (immediate resume). The
    # tx port therefore receives pause_packets PFC frames, counted against
    # priority groups 3 and 4 only.
    pause = config.flows.flow(name="pfc_pause")[-1]
    pause.tx_rx.port.tx_name = rx.name
    pause.tx_rx.port.rx_name = tx.name
    pfc = pause.packet.pfcpause()[-1]
    pfc.src.value = "00:AB:BC:AB:BC:AB"
    pfc.control_op_code.value = 257
    class_enable_vector = 0
    for priority in lossless_priorities:
        class_enable_vector |= 1 << priority
    pfc.class_enable_vector.value = class_enable_vector
    for i in range(8):
        getattr(pfc, "pause_class_%d" % i).value = 0
    pause.duration.fixed_packets.packets = pause_packets
    pause.size.fixed = size
    pause.rate.percentage = 10
    pause.metrics.enable = True

    utils.start_traffic(api, config)

    utils.wait_for(
        lambda: stats_ok(
            api,
            utils,
            packets,
            pause_packets,
            len(config.flows) - 1,
            lossless_priorities,
        ),
        "port/flow stats and PFC receive counters to be as expected",
        timeout_seconds=60,
    )


def pfc_rx_by_group(port_results, port_name):
    """Return {priority_group: frames_rx} for the named port's PFC counters,
    or {} when the port reports no PFC."""
    for port in port_results:
        if port.name == port_name:
            pfc = port.get("pfc")
            if pfc is None:
                return {}
            return {
                group.priority_group: group.frames_rx
                for group in pfc.priority_groups
            }
    return {}


def stats_ok(api, utils, packets, pause_packets, data_flow_count, paused):
    """
    Returns True once the data/pause traffic and the per-group PFC receive
    counters are all as expected, False while counters are still accumulating.
    """
    port_results, flow_results = utils.get_all_stats(api)

    # the data and pause flows must have run to completion first
    if len(flow_results) != data_flow_count + 1:
        return False
    for f in flow_results:
        if f.name.startswith("data_p"):
            if f.frames_tx != packets or f.frames_rx != packets:
                return False
        elif f.name == "pfc_pause":
            if f.frames_tx != pause_packets:
                return False

    # Only tx enables PFC priorities, so only tx reports priority groups. With
    # the default pfc_class_N = N mapping the in-effect groups equal the
    # enabled (paused) priorities, and tx (which receives the pause frames)
    # shows pause_packets on each. rx enables no priorities and reports none.
    expected_groups = sorted(paused)
    tx_pfc = pfc_rx_by_group(port_results, "tx")
    rx_pfc = pfc_rx_by_group(port_results, "rx")

    if sorted(tx_pfc) != expected_groups:
        return False
    if rx_pfc != {}:
        return False

    for group in expected_groups:
        if tx_pfc[group] != pause_packets:
            return False

    return True
