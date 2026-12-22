### Abstract

In snappi_IxNetwork we simulate object of devices, interfaces, protocol interfaces and routes according to snappi object. 
In order to build up a multiple device (say 1000 device in each port) we normally end up with millions of objects which will impact performance 
(sometime IxNetwork not support those many object). 
We have designed an optimization technique for the compaction of these objects. 

The compaction mechanism will help to simplify IxNetwork Scenarios by cumulating elements with identical sub-hierarchies 
(network device, L23 Protocol stacks, network groups, route ranges). 
The technique will help to reduce the memory need and the necessary processing time for running the scenario.


### Details of the solution 

In snappi we create and store objects in a tree structure right from device to various layered protocol stack and network ranges. 
These objects get stored in a hierarchical manner. 
We will leverage these nodes to segregate the group with the help of dependent node and its attributes. 
We traverse from the top of our node to extreme bottom till our supported layer. 
This goes on recursively till we cover the leave of the node. 
Then as per below diagram we will check the relevant information which can be clubbed and fit within snappi_IxNetwork existing design paradigm.


### Compactor Diagram

# ![diagram](compactor_diagram.PNG)


### Keeping each device separate in the IxNetwork UI

By default, when several devices in your configuration are set up the same way
(for example, hosts that differ only in their VLAN, MAC address and IP
address), snappi groups them into a single entry in the IxNetwork UI. The entry
shows something like "3 devices". This keeps large configurations small and
quick to load.

The downside is that the devices can no longer be handled one at a time in the
UI. For example, you cannot start or stop the protocols of just one of them.

If you need each device to appear on its own, turn this grouping off before 
applying your configuration:

```python
api = snappi.api(location="<chassis>", ext="ixnetwork")
api.enable_device_compaction(False)
api.set_config(config)
```

Each device then appears as its own entry in the UI, named after the device.

Good to know:

- Call it before `set_config`. The setting is read while the configuration
  is being built, so calling it after `set_config` has no effect until the
  next `set_config` call.
- Only the grouping of devices is turned off. Route ranges inside a device
  (for example BGP or ISIS routes) are still grouped.
- Keeping devices separate means more objects to create in IxNetwork. On large
  configurations (hundreds or thousands of devices) applying the configuration
  takes longer. Leave the grouping on unless you need to work with devices
  individually.
- This cannot be combined with port compaction
  (`_enable_port_compaction(True)`). Port compaction combines ports that look
  alike, which would pull the devices back into shared entries, so
  `set_config` rejects the combination with an error. Turn port compaction off
  first.
- The setting belongs to the `api` object, not to the configuration. If you
  reuse the same `api` object for another `set_config` call, the setting stays
  as you left it.
