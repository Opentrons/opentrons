# Pipette QC station calibration

`pipette_qc_station_calibration_ot3.py` is the one-time or periodic Labware
Position Check protocol for the production pipette QC station.

## Why this is a separate protocol

The station's fixed reference pipette is mounted on the right. The assembly QC
protocol also declares the left pipette under test. The standard Flex LPC
selection rule prefers the left pipette when both mounts have the same channel
count. This protocol declares only the fixed right `flex_1channel_1000`, so LPC
can only use the right reference.

## Procedure

1. Install the fixed reference pipette on the right mount.
2. Place the tip racks, reservoir, liquid-probe fixture, and pressure fixture
   in the configured slots. The defaults match the assembly QC protocol.
3. Run this protocol and complete LPC.
4. Confirm the offsets and finish the protocol.
5. Leave the saved offsets in place, then run the normal
   `pipette_assembly_qc_ot3.py` protocol for the left pipette under test.

The station calibration protocol has no pipetting or hardware test steps. Its
purpose is to create the shared labware offsets. The labware definitions and
location sequences intentionally match the assembly QC protocol, which allows
the saved offsets to be reused there.

Run this calibration again after moving a fixture, changing a slot, replacing
the fixed reference pipette, or changing the deck setup. Do not launch LPC from
the assembly QC run to recalibrate the same station with the left pipette.
