"""Calibrate the shared labware positions for the pipette QC station.

This protocol intentionally declares only the fixed right-side reference
pipette.  Running LPC from this protocol therefore cannot select the left
mount, which is reserved for the pipette under test in the assembly QC
protocol.

The labware definitions and default slots match
``pipette_assembly_qc_ot3.py``.  The resulting LPC offsets can consequently be
reused by the assembly QC run when the same labware is installed in the same
slots.
"""

from opentrons.protocol_api import ParameterContext, ProtocolContext


metadata = {"protocolName": "pipette QC station calibration"}

requirements = {"robotType": "Flex", "apiLevel": "2.27"}


REFERENCE_PIPETTE_TYPE = "flex_1channel_1000"

DEFAULT_SLOT_TIP_RACK_1000 = 7
DEFAULT_SLOT_TIP_RACK_200 = 4
DEFAULT_SLOT_TIP_RACK_50 = 1
DEFAULT_SLOT_FIXTURE = 3
DEFAULT_SLOT_RESERVOIR = 8
DEFAULT_SLOT_LIQUID_PROBE = 2


def add_parameters(parameters: ParameterContext) -> None:
    """Expose the station layout while keeping QC's default layout."""
    parameters.add_int(
        display_name="1000ul tiprack slot",
        variable_name="slot_tip_rack_1000",
        minimum=1,
        maximum=12,
        default=DEFAULT_SLOT_TIP_RACK_1000,
        description="The deck slot containing the 1000 uL tip rack.",
    )
    parameters.add_int(
        display_name="200ul tiprack slot",
        variable_name="slot_tip_rack_200",
        minimum=1,
        maximum=12,
        default=DEFAULT_SLOT_TIP_RACK_200,
        description="The deck slot containing the 200 uL tip rack.",
    )
    parameters.add_int(
        display_name="50ul tiprack slot",
        variable_name="slot_tip_rack_50",
        minimum=1,
        maximum=12,
        default=DEFAULT_SLOT_TIP_RACK_50,
        description="The deck slot containing the 50 uL tip rack.",
    )
    parameters.add_int(
        display_name="Reservoir slot",
        variable_name="slot_reservoir",
        minimum=1,
        maximum=12,
        default=DEFAULT_SLOT_RESERVOIR,
        description="The deck slot containing the reservoir.",
    )
    parameters.add_int(
        display_name="Liquid Probe slot",
        # Keep this variable name identical to the assembly QC protocol so a
        # saved runtime-parameter preset can be used for both protocols.
        variable_name="slot_plate",
        minimum=1,
        maximum=12,
        default=DEFAULT_SLOT_LIQUID_PROBE,
        description="The deck slot containing the liquid-probe fixture.",
    )
    parameters.add_int(
        display_name="Pressure Fixture slot",
        variable_name="slot_fixture",
        minimum=1,
        maximum=12,
        default=DEFAULT_SLOT_FIXTURE,
        description="The deck slot containing the QC fixture.",
    )


def run(ctx: ProtocolContext) -> None:
    """Declare the fixed reference and the station labware for LPC."""
    slots = {
        "1000 uL tip rack": ctx.params.slot_tip_rack_1000,
        "200 uL tip rack": ctx.params.slot_tip_rack_200,
        "50 uL tip rack": ctx.params.slot_tip_rack_50,
        "reservoir": ctx.params.slot_reservoir,
        "liquid-probe fixture": ctx.params.slot_plate,
        "pressure fixture": ctx.params.slot_fixture,
    }
    if len(set(slots.values())) != len(slots):
        raise ValueError(
            "Station calibration labware must use a different deck slot for "
            "each item."
        )

    # The right reference is deliberately the only pipette in the protocol.
    ctx.load_instrument(REFERENCE_PIPETTE_TYPE, "right")

    # These definitions and slots intentionally mirror the assembly QC
    # protocol.  LPC stores offsets by definition URI and location sequence,
    # so matching both is required for reuse in the production run.
    ctx.load_labware(
        "opentrons_flex_96_tiprack_50uL", ctx.params.slot_tip_rack_50
    )
    ctx.load_labware(
        "opentrons_flex_96_tiprack_200uL", ctx.params.slot_tip_rack_200
    )
    ctx.load_labware(
        "opentrons_flex_96_tiprack_1000uL", ctx.params.slot_tip_rack_1000
    )
    ctx.load_labware("nest_1_reservoir_195ml", ctx.params.slot_reservoir)
    ctx.load_labware(
        "liquid_probe_fixture",
        ctx.params.slot_plate,
        namespace="custom_beta",
        version=1,
    )
    # The production pressure fixture uses the standard 1000 uL tip-rack
    # definition, matching the assembly QC protocol.
    ctx.load_labware(
        "opentrons_flex_96_tiprack_1000uL", ctx.params.slot_fixture
    )
