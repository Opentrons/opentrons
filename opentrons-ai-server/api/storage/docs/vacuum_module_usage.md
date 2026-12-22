# Flex Vacuum Module Usage Rules

## Overview

This document collects guidelines for creating a valid stack on the Flex Vacuum Module and using the module in a protocol. 

A stack placed on the vacuum base (in slot A3) can include a combination of spacers, collars, and labware. 

### Types in the stack 

Types used in a stack include: 

- Collars: always required in the stack to establish a proper vacuum seal.
    - Short collar (45 mm)
    - Tall collar (74 mm)
- Spacers: can be placed directly on the vacuum base to establish a proper vacuum seal. 
    - Four total spacers: 3.2 mm, 5.2 mm, 7.25 mm, and 12.8 mm 
    - A stack can use up to three of the four total spacers 
    - Stacked directly on the vacuum base and always underneath a collar
    - Can also help ensure a tight seal between two well plates (sample plate and filtration plate)

### Stack combinations

Different stack combinations are optimal for different workflows. 

- Liquid can be collected from a filter plate in a second piece of labware beneath it 
- Or, if no labware is placed beneath it, liquid can be routed directly off-deck to waste. 
- The stack always begins with the vacuum base in slot A3, then: 
    - Optional spacers
    - Collection well plate, if used
    - Short or tall collar (location dependent on combination) 
    - Support grid, if used
    - Sample filter plate
- For a **direct to waste** workflow (if there's no need to collect filtrate from the sample plate in a second piece of labware):
    - No spacers are needed
    - Stack begins with the vacuum base
    - Short or tall collar
    - Support grid
    - Sample filter well plate
- To **collect filtrate** from a sample plate in a second piece of labware; layout 1: 
    - Stack begins with the vacuum base
    - Collection plate (labware)
    - Short or tall collar 
    - Support grid, if used
    - Sample filter well plate (semi-skirted filter plates can be used)
- To **collect filtrate** from a sample plate in a second piece of labware; layout 2: 
    - This is the preferred way to collect filtrate
    - Stack begins with the vacuum base
    - Collection plate (labware)
    - Sample filter plate
    - Short or tall collar 

#### Loading example

Load the vacuum module, spacers, collars, and labware (like the example below for layout 2) to collect filtrate: 

```python
# load vacuum module 
vacuum=protocol.load_module(
    module_name="vacuumModuleV1",
    location="A3"
)

# load collection plate
collection_plate=vacuum.load_labware(
    name="opentrons_96_wellplate_200ul_pcr_full_skirt",
    label="Collection Plate"
)

# load sample filter plate 
filter_plate=collection_plate.load_labware(
    name="millipore_96_wellplate_300ul_filter",
    label="Sample Filter Plate"
)

# load short collar on top of filter_plate
short_collar=vacuum.load_adapter("opentrons_vacuum_manifold_collar_short")
```

### Using in a protocol

- A proper seal is critical for vacuum module function. Use `start_set_vacuum_pressure()` and its `duration_s` and `timeout_s` paramters to run an automated test. The API will raise an error if the module fails to reach the target pressure. 
- Use `move_to_dock()` to move a collar stack from the vacuum module in A3 to the dock in A4. 
- Moving a collar moves the collar and any labware placed on top of it. 
- Use the locations `vacuum` for the vacuum module in slot A3 and `collar` for a collar on the dock in slot A4.
- Use `close_vent()` to close the vent before starting the vacuum pump. 
- When using `start_set_vacuum_pressure()` or `start_set_vacuum_power()`, other Flex commands, like Thermocycler profiles, pipetting, or Heater-Shaker or Temperature Module actions, can be completed simultaneously.
- Users should choose between closed and open loop pressure control: 
    - Closed loop pressure control maintains a constant and exact vacuum pressure and uses `start_set_vacuum_pressure()`. 
    - Open loop pressure control may not maintain an exact pressure and is useful for tasks that don't require a precise vacuum pressure: use `start_set_vacuum_power()` for a task like removing liquid to waste quickly or flushing the system.
- Always deactivate the vacuum after use. This is required to move filter plates or collars from the vacuum module or to pipette into a plate on the module. Use the parameters `equalize_time_s` and `vent_after=True` to give the vacuum a number of seconds (time) to equalize the pressure back to normal. 

### Rules

Additional vacuum module rules: 

- Support grids are optional and do not have a load name to add to the protocol. Users should add them to their stack. Include a comment in the Python file to remind users to add a support grid.
- Specify all spacers are collars by loading in the stack.
- Use `load_adapter_to_dock()` to load a collar on the dock (slot A4) and `load_adapter()` to load a collar or spacers on the vacuum module in slot A3.
- Filter plates cannot be placed on an empty deck slot. Load them on an adapter like a collar, the vacuum module in slot A3, or nested inside of a deeper well plate.
- The Flex Gripper cannot move spacers. 