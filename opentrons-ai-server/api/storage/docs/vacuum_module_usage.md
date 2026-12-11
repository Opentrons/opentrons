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

### Using in a protocol

#### Loading 

First, load the vacuum module, spacers, collars, and labware like in the example below for layout 2 to collect filtrate: 

```python
# load vacuum module 
vacuum=protocol.load_module(
    module_name="vacuumModuleV1",
    location="A3"
)

# load collection plate
collection_plate=

# load sample filter plate 

# load short collar 

### Rules

Additional vacuum module rules: 

- Support grids are optional and do not have a load name to add to the protocol. Users should add them to their stack. Include a comment in the Python file to remind users to add a support grid.