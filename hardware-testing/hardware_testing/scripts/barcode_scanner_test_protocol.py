import asyncio
import time
from typing import Any, Optional, Tuple, List
from datetime import datetime
from pathlib import Path
import enum
import csv
import subprocess
from datetime import datetime
from opentrons import protocol_api
from opentrons.types import Mount, Point, Location, DeckSlotName
from opentrons.hardware_control.peripherals.barcode_scanner import BarcodeScanner
from opentrons.hardware_control.types import BoardRevision, Axis
from opentrons.hardware_control.ot3api import OT3API
from opentrons.protocol_engine.types import DeckSlotLocation 

metadata = {"protocolName": "find barcode scanner extents"}
requirements = {"robotType": "Flex", "apiLevel": "2.21"}

MOVE_LEN = 5
RETRIES = 1
FIRST_BARCODE_RETRIES = 10
SCAN_TIMEOUT_MS = 250
STARTING_READ_OFFSET = Point(x=5, y=75, z=245)
# Warning: the y coord in CAMERA_POS_OFFSET is where I think the camera actually is. Dont move to this
CAMERA_POS_OFFSET = {
    "tall": Point(x=5, y=60, z=245),
    "short": Point(x=5, y=60, z=180),
    "really_short": Point(x=5, y=60, z=135)
}
# find out the point the short one sits at
Y_OFFSET_MIDDLE_READ = Point(y=100)
MAX_POSITIONS = {Axis.X: 448.5, Axis.Y: 415, Axis.Z_L: 255.675}
MIN_HEIGHT = 75

# tuple of 0, 1, 2 corresponding to x, y, z and direction
class Directions(enum.Enum):
    Y_BACK = enum.auto()
    X_RIGHT = enum.auto()
    X_LEFT = enum.auto()
    Z_DOWN = enum.auto()

SIGNS_FOR_DIRECTION = {
    Directions.Y_BACK: 1,
    Directions.X_RIGHT: 1,
    Directions.X_LEFT: -1,
    Directions.Z_DOWN: -1,
}

def add_parameters(parameters: protocol_api.Parameters) -> None:
    parameters.add_int(
        "angle",
        "angle",
        default=0,
        minimum=-90,
        maximum=90,
        description="barcode scanner angle to test at."
    )
    parameters.add_int(
        "repetitions",
        "repetitions",
        default=15,
        minimum=5,
        maximum=45,
        description="number of tests to run."
    )
    parameters.add_str(
        "adapter height", 
        "mount_height",
        description="Which scanner mount labware to use, short or tall", 
        choices=[
            {
                "display_name": "short",
                "value": "short",
            },
            {
                "display_name": "tall",
                "value": "tall",
            }, 
        ],
        default="tall"
    )
    parameters.add_str(
        "mount", 
        "mount",
        description="Which pipette mount to use", 
        choices=[
            {
                "display_name": "left",
                "value": "left",
            },
            {
                "display_name": "right",
                "value": "right",
            }, 
        ],
        default="left"
    )

async def _scan_barcode(self, ctx: protocol_api.ProtocolContext) -> Optional[str]:  # noqa: ANN001
    if ctx.is_simulating():
        return
    scanner = self.attached_peripherals[0]
    return await scanner.scan_barcode()

async def _configure_scanner(self, ctx.: protocol_api.ProtocolContext) -> None:
    if ctx.is_simulating():
        return
    scanner = self.attached_peripherals[0]
    await scanner.set_scan_timeout(SCAN_TIMEOUT_MS)

"""
procedure is:

go to a middle y position 
find every z position with a valid reading
for each y:
    do a z axis search, make a list of all valid z axis positions
    for each valid z axis position:
      left and right search
"""

def move_and_scan(
        ctx: protocol_api.ProtocolContext, 
        api: OT3API, 
        pip: protocol_api.InstrumentContext, 
        mount: Mount, 
        delta_pt: Point
) -> bool:
    if ctx.is_simulating():
        return True
    # move and return whether a barcode has been found
    current_pos = api.current_position_ot3(mount)
    z_ax = Axis.Z_L if mount == Mount.LEFT else Axis.Z_R
    current_point = Point(
        x=current_pos[Axis.X], y=current_pos[Axis.Y], z=current_pos[z_ax]
    )
    dest = current_point + delta_pt

    if any(
        [dest.x > MAX_POSITIONS[Axis.X], dest.y > MAX_POSITIONS[Axis.Y], dest.z > MAX_POSITIONS[Axis.Z]]
    ):
        ctx.comment(f"got to end of robot axis, returning")
        return False

    pip.move_to(Location(dest, labware=None))
    # try to read barcode
    barcode = None
    barcode = api.scan_barcode(ctx)
    ctx.comment(f"barcode = {barcode}")
    return barcode is not None

def find_bounds(
    ctx: protocol_api.ProtocolContext, 
    api: OT3API, 
    pip: protocol_api.InstrumentContext, 
    mount: Mount, 
    delta_pt: Point, 
    retries: int = RETRIES,
) -> List[float]:
    z_ax = Axis.Z_L if mount == Mount.LEFT else Axis.Z_R

    valid_positions = []
    scans_failed = 0
    last_scan_failed = True
    while scans_failed <= retries:
        if last_scan_failed:
            this_move = Point(x=0, y=0, z=0)
        else:
            this_move = delta_pt

        if move_and_scan(ctx=ctx, api=api, pip=pip, mount=mount, delta_pt=this_move):
            cur_pos = api.current_position_ot3(mount)
            cur_point = Point(cur_pos[Axis.Z], cur_pos[Axis.Y], cur_pos[z_ax])
            valid_positions.append(cur_point) 
            last_scan_failed = False
        else:
            scans_failed += 1
            last_scan_failed = True
        if ctx.is_simulating():
            scans_failed += 1
        #ctx.pause(f"scans failed = {scans_failed}")
    checked_list = list(set(valid_positions))
    checked_list.sort()
    return checked_list

def find_list_valid_positions(
        ctx: protocol_api.ProtocolContext, 
        api: OT3API, 
        pip: protocol_api.InstrumentContext, 
        mount: Mount, 
        direction: Directions, delta: float
) -> List[float]:
    """Find a list of valid positions to iterate over later."""
    movement_sign = SIGNS_FOR_DIRECTION[direction]
    ctx.comment(f"finding valid positions moving {direction.name}")
    if direction == Directions.Y_BACK:
        delta_pt = Point(y=movement_sign * delta)
        axis = Axis.Y
    elif direction == Directions.Z_DOWN:
        delta_pt = Point(z=movement_sign * delta)
        if mount == Mount.LEFT:
            axis = Axis.Z_L
        else:
            axis = Axis.Z_R
    else: 
        raise ValueError(f"invalid direction in list func: {direction.name}")
    first_barcode_found = False
    # try to read barcode
    barcode = api.scan_barcode(ctx)
    ctx.comment(f"barcode = {barcode}")
    if barcode is not None:
        first_barcode_found = True
    # move down to find the z axis bounds for reading
    bottom_bound_reached = False
    current_position = api.current_position_ot3(mount)
    valid_positions = []
    tries = 0
    # tries to find first available barcode but quits after a few
    while not first_barcode_found:
        first_barcode_found = move_and_scan(
            ctx=ctx, api=api, pip=pip, mount=mount, delta_pt=delta_pt
        )
        tries += 1
        if tries >= FIRST_BARCODE_RETRIES:
            ctx.comment(f"no barcode found at this level")
            return []
    return find_bounds(ctx=ctx, api=api, pip=pip, mount=mount, delta_pt=delta_pt)

def find_valid_horizontal_positions(
    ctx: protocol_api.ProtocolContext, 
    writer: csv.writer, 
    api: OT3API, 
    pip: protocol_api.InstrumentContext, 
    mount: Mount, 
    direction: Directions, 
    delta: float
) -> None:
    # find and write to csv all the valid left and right positions at a given z and y
    movement_sign = SIGNS_FOR_DIRECTION[direction]
    ctx.comment(f"finding valid positions moving {direction.name}")
    axis = Axis.X
    z_ax = Axis.Z_L if mount == Mount.LEFT else Axis.Z_R
    if direction == Directions.X_LEFT:
        delta_pt = Point(x=movement_sign * delta)
    elif direction == Directions.X_RIGHT:
        delta_pt = Point(x=movement_sign * delta)
    else: 
        raise ValueError(f"direction must be left or right, is {direction.name}")

    current_position = api.current_position_ot3(mount)
    # try to read barcode
    barcode = api.scan_barcode(ctx)
    ctx.comment(f"first barcode in {direction.name} = {barcode}")
    writer.writerow([current_position[Axis.X], current_position[Axis.Y], current_position[z_ax], barcode])

    find_bounds(ctx=ctx, api=api, pip=pip, mount=mount, delta_pt=delta_pt)

def run(ctx: protocol_api.ProtocolContext) -> None:
    
    mount = Mount.RIGHT if ctx.params.mount == "right" else Mount.LEFT
    which_barcode_mount = ctx.params.mount_height
    repetitions = ctx.params.repetitions
    angle = ctx.params.angle

    api = ctx._core.get_hardware()
    OT3API.scan_barcode = _scan_barcode

    pip = ctx.load_instrument("flex_1channel_50", str(ctx.params.mount))

    deck_slot_2_pos = ctx.deck.get_slot_center(2)
    starting_read_pos = deck_slot_2_pos + STARTING_READ_OFFSET 

    camera_pos = deck_slot_2_pos + CAMERA_POS_OFFSET[which_barcode_mount] 

    if ctx.is_simulating():
        return

    timestamp = datetime.now().isoformat(timespec="seconds")
    result_file_path = Path(f"/data/barcode_data_{which_barcode_mount}_mount_{timestamp}.csv")

    if ctx.is_simulating():
        result_file_path = "~"
   
    with open(result_file_path, "w") as datafile:
        writer = csv.writer(datafile)
        writer.writerow([f"starting position = {starting_read_pos}"])
        writer.writerow([f"camera position = {camera_pos}"])
        writer.writerow(["X", "Y", "Z", "barcode"])
        
        for rep in range(repetitions):
            run_for_angle(
                ctx=ctx, api=api, mount=mount, pip=pip, angle=angle, writer=writer, starting_read_pos=starting_read_pos
            )

def run_for_angle(
    ctx: protocol_api.ProtocolContext, 
    api: OT3API, 
    mount: Mount, 
    pip: protocol_api.InstrumentContext,
    angle: int, 
    writer: csv.writer,
    starting_read_pos: Point
) -> None:
    z_ax = Axis.Z_L if mount == Mount.LEFT else Axis.Z_R
    
    writer.writerow([])
    writer.writerow([f"ANGLE = {angle}"])

    z_level = starting_read_pos.z
    no_reads_this_level = 0
    reached_bottom = False
    done = False
    first_scan_found = False
    while not reached_bottom:
        z_level_start_position = Point(x=starting_read_pos.x, y=starting_read_pos.y, z=z_level)
        ctx.comment(f"z level = {z_level}")
        # move to new z level
        pip.move_to(Location(z_level_start_position, labware=None))
        valid_y_points = find_list_valid_positions(
            ctx=ctx, api=api, pip=pip, mount=mount, direction=Directions.Y_BACK, delta=MOVE_LEN
        )
        valid_y_positions = [pt.y for pt in valid_y_points]
        # keep track of how many z levels miss so we can speed up the protocol
        if len(valid_y_positions) == 0:
            no_reads_this_level += 1
        else:
            first_scan_found = True
            
        ctx.comment(f"valid y positions = {valid_y_positions}")
        # reset after finding positions to iterate over
        pip.move_to(Location(z_level_start_position, labware=None))
        for y_pos in valid_y_positions:
            y_reset_pos = Point(
                x=z_level_start_position.x, y=y_pos, z=z_level
            )
            ctx.comment(f"moving back to {y_pos}")
            # move to new y position
            pip.move_to(Location(y_reset_pos, labware=None))
            # find all valid scans to the left and right
            for lr_dir in [Directions.X_LEFT, Directions.X_RIGHT]:
                find_valid_horizontal_positions(ctx=ctx, writer=writer, api=api, pip=pip, mount=mount, direction=lr_dir, delta=MOVE_LEN)
                # reset to center of y and z pos after
                pip.move_to(Location(y_reset_pos, labware=None))

        z_level -= MOVE_LEN
        reached_bottom = z_level < MIN_HEIGHT 
        bottom_of_scan_range = first_scan_found and no_reads_this_level >= 4
        
