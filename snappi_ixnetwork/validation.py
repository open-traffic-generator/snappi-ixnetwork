from snappi_ixnetwork.device.macsec import Macsec
from snappi_ixnetwork.device.rocev2 import RoCEv2


class Validation(object):
    """Validate the configuration

    Ensures entire configuration has unique names

    Args
    ----
    - ixnetworkapi (Api): instance of the ixnetworkapi class
    """

    def __init__(self, ixnetworkapi):
        self._api = ixnetworkapi

    def validate_config(self):
        self._unique_name_errors = []
        self.__check_config_objects(self._api.snappi_config, item_ids=[])
        if len(self._unique_name_errors) > 0:
            raise NameError(", ".join(self._unique_name_errors))
        Macsec.validate_config(self._api.snappi_config)
        RoCEv2.validate_config(self._api.snappi_config)
        self.validate_pfc_pause_generation(self._api.snappi_config)

    @staticmethod
    def validate_pfc_pause_generation(config):
        """Validate layer1.pfc_pause_generation of every layer1 entry.

        Raises ValueError on: high_threshold <= low_threshold, a duplicate
        priority, mixed classifier choices, or a DSCP value used by more
        than one priority.
        """
        layer1_list = config.get("layer1")
        if layer1_list is None:
            return
        for layer1 in layer1_list:
            pfc = layer1.get("pfc_pause_generation")
            if pfc is None:
                continue
            where = "layer1[%s].pfc_pause_generation" % layer1.get("name")
            high = pfc.get("high_threshold", with_default=True)
            low = pfc.get("low_threshold", with_default=True)
            if high <= low:
                raise ValueError(
                    "%s: high_threshold (%s) must be greater than "
                    "low_threshold (%s)" % (where, high, low)
                )
            priorities = pfc.get("priorities")
            if priorities is None or len(priorities) == 0:
                raise ValueError(
                    "%s: at least one priority is required" % where
                )
            seen_priorities = set()
            dscp_owner = {}
            choices = set()
            for entry in priorities:
                priority = entry.get("priority")
                if priority in seen_priorities:
                    raise ValueError(
                        "%s: priority %s appears more than once"
                        % (where, priority)
                    )
                seen_priorities.add(priority)
                classifier = entry.get("classifier", with_default=True)
                choice = classifier.get("choice", with_default=True)
                choices.add(choice)
                if choice != "dscp":
                    continue
                values = classifier.dscp.get("values")
                for value in values if values is not None else []:
                    if value in dscp_owner:
                        raise ValueError(
                            "%s: DSCP %s is used by both priority %s and "
                            "priority %s"
                            % (where, value, dscp_owner[value], priority)
                        )
                    dscp_owner[value] = priority
            if len(choices) > 1:
                raise ValueError(
                    "%s: all priorities must use the same classifier "
                    "choice, found %s" % (where, sorted(choices))
                )

    def __check_config_objects(self, config_item, item_ids):
        if config_item is None:
            return
        config_item.validate()

        if (
            hasattr(config_item, "choice") is True
            and getattr(config_item, "choice") is None
        ):
            return

        for attr_name in config_item._properties:
            if attr_name.startswith("_") or attr_name == "parent":
                continue
            attr_value = config_item.get(attr_name)
            if callable(attr_value) is True:
                continue

            if attr_name == "name":
                if attr_value in self._api._config_objects:
                    self._unique_name_errors.append(
                        '%s.name: "%s" is not unique'
                        % (config_item.__class__.__name__, attr_value)
                    )
                # None names are permitted: many anonymous config objects
                # (e.g. route ranges, VLAN sub-objects) do not require a name.
                if attr_value is None:
                    continue
                else:
                    self._api._config_objects[attr_value] = config_item
            elif "__module__" in dir(attr_value):
                if attr_value.__module__.startswith("snappi"):
                    if "__next__" in dir(attr_value):
                        for item in attr_value:
                            item_id = id(item)
                            if item_id in item_ids:
                                continue
                            if getattr(item, "parent", None) is not None:
                                item_ids.append(item_id)
                                self.__check_config_objects(
                                    item.parent, item_ids
                                )
                            else:
                                self.__check_config_objects(item, item_ids)
                    else:
                        self.__check_config_objects(attr_value, item_ids)
