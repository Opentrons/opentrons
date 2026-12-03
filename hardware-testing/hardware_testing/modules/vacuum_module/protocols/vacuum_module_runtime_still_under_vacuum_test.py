"""Runtime-only test for vacuumModuleUnderVacuum on moveLabware.

Analysis treats a vent plus any positive equalize timeout as clearing residual
vacuum, so this protocol passes analysis. On hardware the equalize wait returns
when the timeout expires even if the chamber is still below atmosphere, and the
following gripper move fails with the recoverable ``vacuumModuleUnderVacuum``
error.

Expected flow:
1. Analysis allows the move off the module.
2. On hardware the short equalize wait ends while the chamber is still under vacuum.
3. The gripper move to the dock fails with ``vacuumModuleUnderVacuum``.
4. Recovery opens the vent and waits for pressure to equalize, then retries the move.
"""
from typing import cast

from opentrons.protocol_api import (
    ParameterContext,
    ProtocolContext,
    VacuumModuleContext,
)

metadata = {
    "protocolName": "Vacuum Module Runtime Still Under Vacuum",
    "author": "Opentrons <protocols@opentrons.com>",
    "description": (
        "Passes analysis, then fails moveLabware on hardware with "
        "vacuumModuleUnderVacuum because equalization is given too little time."
    ),
}
requirements = {
    "robotType": "Flex",
    "apiLevel": "2.31",
}


def add_parameters(parameters: ParameterContext) -> None:
    """Runtime parameters."""
    parameters.add_str(
        variable_name="collar",
        display_name="Vacuum Collar",
        description="Collar loaded on the vacuum module dock.",
        default="opentrons_vacuum_manifold_collar_short",
        choices=[
            {
                "display_name": "Opentrons: Short",
                "value": "opentrons_vacuum_manifold_collar_short",
            },
            {
                "display_name": "Opentrons: Tall",
                "value": "opentrons_vacuum_manifold_collar_tall",
            },
            {
                "display_name": "Millipore: Short",
                "value": "millipore_vacuum_manifold_collar_short",
            },
            {
                "display_name": "Millipore: Tall",
                "value": "millipore_vacuum_manifold_collar_tall",
            },
        ],
    )
    parameters.add_int(
        display_name="Target Pressure (mbar)",
        variable_name="target_pressure_mbar",
        description="Gauge pressure setpoint. More negative = stronger vacuum.",
        default=-300,
        minimum=-800,
        maximum=-50,
    )
    parameters.add_int(
        display_name="Vacuum Hold (seconds)",
        variable_name="vacuum_hold_seconds",
        description="Timed pump run before the vent opens.",
        default=10,
        minimum=5,
        maximum=120,
    )
    parameters.add_int(
        display_name="Equalize Timeout (seconds)",
        variable_name="equalize_timeout_seconds",
        description="Wait after venting. Use 1s so hardware stays under vacuum.",
        default=1,
        minimum=1,
        maximum=3,
    )


def run(ctx: ProtocolContext) -> None:
    """Pull vacuum, vent briefly, then move labware while still under vacuum."""
    vm_mod = cast(
        VacuumModuleContext,
        ctx.load_module(module_name="vacuumModuleV1", location="A3"),
    )

    collar = vm_mod.load_adapter_to_dock(ctx.params.collar)  # type: ignore[attr-defined]
    target_pressure = ctx.params.target_pressure_mbar  # type: ignore[attr-defined]
    hold_seconds = ctx.params.vacuum_hold_seconds  # type: ignore[attr-defined]
    equalize_seconds = ctx.params.equalize_timeout_seconds  # type: ignore[attr-defined]

    ctx.home()

    ctx.comment("Move collar from dock onto vacuum module.")
    ctx.move_labware(collar, vm_mod, use_gripper=True)

    ctx.comment(
        f"Evacuate to {target_pressure} mbar for {hold_seconds}s, then vent and "
        f"wait only {equalize_seconds}s. Analysis records the chamber as equalized. "
        "Hardware will still be under vacuum."
    )
    vm_mod.close_vent()
    vacuum_task = vm_mod.start_set_vacuum_pressure(
        target_pressure,
        hold_seconds,
        vent_after=True,
        equalize_timeout_s=equalize_seconds,
    )
    ctx.wait_for_tasks([vacuum_task])

    ctx.comment(
        "NEXT MOVE SHOULD FAIL on real hardware with recoverable error "
        "vacuumModuleUnderVacuum. Analysis allows this move."
    )
    ctx.pause(
        "Ready to attempt the move. On hardware, expect vacuumModuleUnderVacuum. "
        "Use recovery to vent and wait, then retry."
    )

    ctx.move_labware(collar, vm_mod.manifold_dock, use_gripper=True)  # type: ignore[attr-defined]

    ctx.comment(
        "Move succeeded. If this followed recovery, venting and retrying worked."
    )
