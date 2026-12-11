from snappi_ixnetwork.device.lag_macsec import LagMacsec
from snappi_ixnetwork.device.macsec import Macsec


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
        LagMacsec.validate(self._api.snappi_config)
        for lag_name in LagMacsec.validate_flows(self._api.snappi_config):
            self._api.warning(
                "Flows over lag %s set the MacsecHw member port metadata "
                "by member position (id and SC index counted from %d). "
                "This is not confirmed on hardware, verify traffic on "
                "every member port" % (lag_name, LagMacsec.MEMBER_ID_BASE)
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
