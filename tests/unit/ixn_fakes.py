"""In-memory stand-ins for the IxNetwork RestPy objects that the packet header
translations (igmp.py, pim.py) write to, so their unit tests need neither an
API server nor a chassis."""

from mock import MagicMock
from snappi_ixnetwork.trafficitem import TrafficItem


class FakeField(object):
    """A RestPy Field. AddLevel / AddChildLevel are handled by the stack."""

    def __init__(self, stack, field_type_id, owner=None):
        self.stack = stack
        self.owner = owner
        self.FieldTypeId = field_type_id
        self.OptionalEnabled = True
        self.Auto = None
        self.ValueType = None
        self.SingleValue = None
        self.ValueList = None

    def AddLevel(self):
        self.stack.add_level(self)

    def AddChildLevel(self):
        self.stack.add_child_level(self)


class FakeStack(object):
    """Base of the fake stacks, subclasses provide ``fields()`` (in wire
    order), ``add_level`` and ``add_child_level``."""

    def __init__(self, stack_type_id):
        self.StackTypeId = stack_type_id
        # IxNetwork: the first AddLevel / AddChildLevel of a level only
        # activates the level that is already there
        self._activated = set()

    def activate_first(self, key):
        """True when the call only activated the existing level."""
        if key in self._activated:
            return False
        self._activated.add(key)
        return True

    def fields(self):
        raise NotImplementedError

    @property
    def Field(self):
        return MagicMock(find=lambda: list(self.fields()))


class FakeConfigElement(object):
    def __init__(self, *stacks):
        self._stacks = stacks

    @property
    def Stack(self):
        return MagicMock(
            find=lambda StackTypeId: [
                s for s in self._stacks if s.StackTypeId == StackTypeId
            ]
        )


def traffic_item_for(*stacks):
    """A TrafficItem whose IxNetwork session has one traffic item, with one
    config element that holds the given stacks."""
    api = MagicMock()
    item = MagicMock()
    item.ConfigElement.find.return_value = [FakeConfigElement(*stacks)]
    api._ixnetwork.Traffic.TrafficItem.find.return_value = [item]
    return TrafficItem(api)


def run_post_process(post_process, config, *stacks):
    traffic_item = traffic_item_for(*stacks)
    traffic_item._config = config
    traffic_item.copy_flow_packet(config)
    post_process(traffic_item)
    return traffic_item


def new_flow(config):
    flow = config.flows.flow(name="f1")[-1]
    flow.tx_rx.port.tx_name = "tx"
    flow.tx_rx.port.rx_name = "rx"
    return flow
