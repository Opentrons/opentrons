"""Plate Hotel functional test for the Incubator POC.

Checks the inductive sensor on each axis, homes every axis, then lets the
operator jog the axes from the keyboard and save a position. The calibration
jogs the barcode scanner onto each rack barcode and each slot barcode and saves
those positions back into the settings JSON. Results are logged to a
timestamped CSV file.

Windows only (uses msvcrt for keyboard input). Run from the ``hardware-testing`` folder:

    python -m hardware_testing.drivers.incubator_poc.platehotel_functional_test --mode all

``--mode functional`` runs only the sensor check, barcode scanner check, home and jog;
``--mode calibration`` runs only the rack and slot barcode calibration.
"""

import argparse
import asyncio
import csv
import datetime
import json
import msvcrt
import os
import time
import traceback
from typing import Any, Optional

import serial.tools.list_ports

from opentrons.drivers.barcode_scanner.rtscanner_driver import RTScanner
from hardware_testing.drivers.barcode_scanner import barcode_scanner_helpers
from hardware_testing.drivers.incubator_poc import IncubatorPocDriver
from hardware_testing.drivers.incubator_poc.types import IncubatorPocAxis, Direction
from hardware_testing.drivers.incubator_poc.platehotel_config import (
    load_settings,
    PlateHotelSettings,
)

# USB IDs used to find the Plate Hotel and barcode scanner serial ports.
PLATEHOTEL_PID = 61220
PLATEHOTEL_VID = 1155
BARCODE_SCANNER_PID = 61220
BARCODE_SCANNER_VID = 7851

# Axes to configure, home and jog. Homing runs in this order.
ALL_AXES = [IncubatorPocAxis.X, IncubatorPocAxis.L, IncubatorPocAxis.Z]

# Jog step sizes (mm for X/Z, degrees for L); "+" and "-" step through these.
STEP_OPTIONS = [0.1, 0.5, 1.0, 5.0, 10.0, 20.0]
DEFAULT_STEP_INDEX = 3

# Key -> (axis, direction sign). Arrow keys arrive from msvcrt as a prefix byte
# followed by one of H/P/K/M, which is why those letters appear here.
JOG_KEYS = {
    b"H": (IncubatorPocAxis.X, -1),  # up arrow: X forward (into the rack)
    b"P": (IncubatorPocAxis.X, +1),  # down arrow: X backward
    b"M": (IncubatorPocAxis.L, -1),  # right arrow: theta negative
    b"K": (IncubatorPocAxis.L, +1),  # left arrow: theta positive
    b"q": (IncubatorPocAxis.Z, +1),  # Z up
    b"a": (IncubatorPocAxis.Z, -1),  # Z down
}
# First byte msvcrt returns for arrow/function keys; the real key code follows.
ARROW_PREFIXES = (b"\x00", b"\xe0")

# Printed when jogging starts.

JOG_HELP = """
    Up / Down arrows   move X forward / backward
    Left / Right       rotate theta left / right
    q / a              move Z up / down
    + / -              increase / decrease the step size
    Enter              save the current position
    Esc                quit jogging without saving
"""


def clear_kb_buffer() -> None:
    """Drop any queued key presses so held keys don't queue up extra moves."""
    while msvcrt.kbhit():
        msvcrt.getch()


# Home the axes. Homing sets each axis's tracked position to 0, which every
# absolute move_to_position() call is measured from.
async def home(driver: IncubatorPocDriver, axes: list[IncubatorPocAxis]) -> None:
    for axis in axes:
        if axis == IncubatorPocAxis.L or axis == IncubatorPocAxis.Z:
            await driver.home_axis(axis, Direction.RETRACT)
        else:
            # The X home switch is on the extend side.
            await driver.home_axis(axis, Direction.EXTEND)


# Disable stallguard for the axes
async def disable_stallguard(
    driver: IncubatorPocDriver, axes: list[IncubatorPocAxis]
) -> None:
    for axis in axes:
        await driver.set_stallguard_threshold(axis, False, 0)


# Set the run and hold motor currents for the axes
async def set_motor_currents(
    driver: IncubatorPocDriver,
    settings: PlateHotelSettings,
    axes: list[IncubatorPocAxis],
) -> None:
    for axis in axes:
        await driver.set_run_current(axis, settings.axes[axis].run_current)
        await driver.set_ihold_current(axis, settings.axes[axis].hold_current)


async def check_barcode_presence(
    scanner: RTScanner, rack_number: str, step: str
) -> tuple:
    """Scan and return (label, labware_present, step).

    A known rack/slot label being readable means the slot is empty; anything
    else (including no read) counts as labware present.
    """
    barcode = await scanner.scan_barcode()
    print(f"Barcode: {barcode}")
    label, present = barcode_scanner_helpers.evaluate_barcode(barcode, rack_number)
    if present:
        print(f"Labware present in rack {rack_number} in {step}")
    else:
        print(f"Labware not present ({label}) in rack {rack_number} in {step}")
    return (label, present, step)


async def check_inductive_sensor(
    driver: IncubatorPocDriver, axis: IncubatorPocAxis, timeout_s: float = 30.0
) -> bool:
    """Wait for the axis's inductive sensor to detect metal; False on timeout."""
    # X reads its extend switch; Z and L read their retract switch.
    direction = Direction.EXTEND if axis == IncubatorPocAxis.X else Direction.RETRACT
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        status = await driver.get_limit_switches_status()
        print(f"Sensor status: {status}")
        if status.get(axis, direction):
            return True
        await asyncio.sleep(0.1)
    return False


async def jog_axes(driver: IncubatorPocDriver) -> Optional[dict]:
    """Jog the axes from the keyboard.

    Returns the saved {axis: position} on Enter, or None if Esc is pressed.
    Axes must be homed first so their positions are known.
    """
    # Track targets locally and move to absolute positions, so each key press
    # moves exactly one step from where the axis already is.
    positions = {axis: driver.get_current_position(axis) for axis in ALL_AXES}
    step_index = DEFAULT_STEP_INDEX
    print(JOG_HELP)
    print(f"Step size: {STEP_OPTIONS[step_index]}")
    while True:
        # Blocks until a key is pressed. Arrow keys send two bytes; read the
        # second one to get the actual key code.
        key = msvcrt.getch()
        if key in ARROW_PREFIXES:
            key = msvcrt.getch()

        if key == b"\r":  # Enter
            clear_kb_buffer()
            print("\nThe location has been saved!\n")
            return positions
        elif key == b"\x1b":  # Esc
            clear_kb_buffer()
            print("Jog cancelled")
            return None
        elif key == b"+":
            step_index = min(step_index + 1, len(STEP_OPTIONS) - 1)
        elif key == b"-":
            step_index = max(step_index - 1, 0)
        elif key in JOG_KEYS:
            axis, sign = JOG_KEYS[key]
            positions[axis] += sign * STEP_OPTIONS[step_index]
            await driver.move_to_position(axis, positions[axis])
        # Ignore keys pressed during the move so a held key doesn't keep jogging.
        clear_kb_buffer()

        print(
            f"X: {positions[IncubatorPocAxis.X]:.2f}  "
            f"Z: {positions[IncubatorPocAxis.Z]:.2f}  "
            f"L: {positions[IncubatorPocAxis.L]:.2f}  "
            f"Step size: {STEP_OPTIONS[step_index]}"
        )


def save_calibration(settings_path: str, section: str, key: str, value: Any) -> None:
    """Write one value into a section of the settings JSON, e.g. rack_barcode_locations["2"].

    The whole file is re-read and rewritten, so all other settings are kept
    (the JSON formatting is normalized to 4-space indents).
    """
    with open(settings_path) as f:
        config = json.load(f)
    config.setdefault(section, {})[key] = value
    with open(settings_path, "w") as f:
        json.dump(config, f, indent=4)


async def jog_to_barcode(
    driver: IncubatorPocDriver, scanner: RTScanner, target: str
) -> Optional[dict]:
    """Jog onto a barcode, scan it, and ask the operator to accept the position.

    Repeats until the operator saves with "y". Returns the accepted
    {axis: position}, or None if they skip with Esc.
    """
    while True:
        print(
            f"\nJog the scanner onto the barcode for {target}, "
            "then press Enter (Esc to skip)"
        )
        positions = await jog_axes(driver)
        if positions is None:
            print(f"Skipped {target}")
            return None
        # Scan so the operator can confirm the barcode is readable from here.
        barcode = await scanner.scan_barcode()
        print(f"Scanned: {barcode if barcode else 'nothing read'}")
        answer = input("Save this location? [y = save, n = jog again]: ")
        if answer.strip().lower() == "y":
            return positions


async def calibrate_barcode_location(
    driver: IncubatorPocDriver,
    scanner: RTScanner,
    settings: PlateHotelSettings,
    settings_path: str,
    rack_number: str,
) -> Optional[list[float]]:
    """Jog the scanner onto a rack's barcode, confirm with a scan, and save the location.

    Returns the saved [X, Z, L], or None if the operator skips with Esc.
    Axes must be homed first.
    """
    # Start facing the rack so only small jogs are needed to find the barcode.
    await driver.move_to_position(
        IncubatorPocAxis.L, settings.rack_location_angular_degrees[rack_number]
    )
    positions = await jog_to_barcode(driver, scanner, f"rack {rack_number}")
    if positions is None:
        return None
    location = [
        round(positions[IncubatorPocAxis.X], 2),
        round(positions[IncubatorPocAxis.Z], 2),
        round(positions[IncubatorPocAxis.L], 2),
    ]
    save_calibration(settings_path, "rack_barcode_locations", rack_number, location)
    print(f"Saved rack {rack_number} barcode location [X, Z, L]: {location}")
    return location


async def calibrate_slot_barcodes(
    driver: IncubatorPocDriver,
    scanner: RTScanner,
    settings: PlateHotelSettings,
    settings_path: str,
    rack_number: str = "1",
) -> dict[str, Optional[float]]:
    """Find the Z of each slot barcode on one rack and save it to slot_barcode_locations.

    All racks have their slot barcodes at the same heights, so the Z values
    found on this rack are used for every rack. Each slot is saved as soon as
    it's accepted, so progress survives a crash. Returns {slot: Z}, with None
    for skipped slots. Axes must be homed first.
    """
    # Face the rack once; only Z changes from slot to slot.
    await driver.move_to_position(
        IncubatorPocAxis.L, settings.rack_location_angular_degrees[rack_number]
    )
    results: dict[str, Optional[float]] = {}
    for slot, slot_height in settings.rack_plate_locations.items():
        # Start at the slot's plate height; its barcode should be close by.
        await driver.move_to_position(IncubatorPocAxis.Z, slot_height)
        positions = await jog_to_barcode(
            driver, scanner, f"slot {slot} on rack {rack_number}"
        )
        if positions is None:
            results[slot] = None
            continue
        z = round(positions[IncubatorPocAxis.Z], 2)
        save_calibration(settings_path, "slot_barcode_locations", slot, z)
        print(f"Saved slot {slot} barcode Z: {z}")
        results[slot] = z
    return results


def scan_port(vid: int, pid: int) -> Optional[str]:
    """Return the serial port of the first USB device matching vid/pid, else None."""
    for port in serial.tools.list_ports.comports():
        if port.vid == vid and port.pid == pid:
            return port.device
    return None


async def check_barcode_scanner(scanner: RTScanner) -> tuple[bool, bool, Optional[str]]:
    """Check the scanner reads nothing with no barcode, then reads any barcode label.

    Returns (empty_ok, label_ok, barcode), where barcode is what the second scan read.
    """
    input("Make sure nothing is in front of the barcode scanner, then press Enter")
    # scan_barcode() returns None when nothing is decoded before its timeout.
    empty_read = await scanner.scan_barcode()
    empty_ok = empty_read is None
    print(f"Empty scan: {'PASS' if empty_ok else 'FAIL'} (read: {empty_read})")

    input("Hold any barcode label in front of the barcode scanner, then press Enter")
    barcode = await scanner.scan_barcode()
    label_ok = bool(barcode)
    print(f"Label scan: {'PASS' if label_ok else 'FAIL'} (read: {barcode})")
    return empty_ok, label_ok, barcode


async def run_functional_test(
    driver: IncubatorPocDriver, scanner: RTScanner, writer: Any
) -> None:
    """Inductive sensor check on every axis, barcode scanner check, then home and a free jog."""
    # Motors are disabled so the operator can hold a plate by the sensors.
    # Note: Don't change the list to ALL_AXES, this function doesn't like lists in a variable, I don't know why.
    await driver.disable_motors(
        [IncubatorPocAxis.X, IncubatorPocAxis.Z, IncubatorPocAxis.L]
    )
    writer.writerow(["Inductive Sensor Check"])
    for axis in ALL_AXES:
        input(
            f"Place a metal plate in front of the inductive sensor on {axis}, then press Enter"
        )
        # Waits up to 30 s for the sensor to trigger.
        present = await check_inductive_sensor(driver, axis)
        print(f"Metal plate {'detected' if present else 'NOT detected'} on {axis}")
        writer.writerow([axis, present])

    writer.writerow(["Barcode Scanner Check"])
    empty_ok, label_ok, barcode = await check_barcode_scanner(scanner)
    writer.writerow(["Empty scan", empty_ok])
    writer.writerow(["Label scan", label_ok, barcode])

    # Note: Don't change the list to ALL_AXES, this function doesn't like lists in a variable, I don't know why.
    await driver.enable_motors(
        [IncubatorPocAxis.X, IncubatorPocAxis.Z, IncubatorPocAxis.L]
    )

    await home(driver, ALL_AXES)
    writer.writerow(["Home", "done"])

    # Free jog to confirm every axis moves in the expected direction.
    saved = await jog_axes(driver)
    if saved is None:
        writer.writerow(["Jog", "cancelled"])
    else:
        writer.writerow(
            [
                "Jog saved position",
                saved[IncubatorPocAxis.X],
                saved[IncubatorPocAxis.Z],
                saved[IncubatorPocAxis.L],
            ]
        )


async def run_calibration(
    driver: IncubatorPocDriver,
    scanner: RTScanner,
    settings: PlateHotelSettings,
    settings_path: str,
    writer: Any,
) -> None:
    """Calibrate the rack barcode locations, then the slot barcode Z heights."""
    # Jog positions are relative to home, so always start from a fresh home.
    # Note: Don't change the list to ALL_AXES, this function doesn't like lists in a variable, I don't know why.
    await driver.enable_motors(
        [IncubatorPocAxis.X, IncubatorPocAxis.Z, IncubatorPocAxis.L]
    )
    await home(driver, ALL_AXES)

    writer.writerow(["Barcode Calibration"])
    for rack_number in settings.rack_location_angular_degrees:
        location = await calibrate_barcode_location(
            driver, scanner, settings, settings_path, rack_number
        )
        writer.writerow([f"Rack {rack_number}", location or "skipped"])

    # Slot barcodes are calibrated on rack 1 only; racks 2 and 3 use the same Z.
    writer.writerow(["Slot Barcode Calibration (Z)"])
    slot_z = await calibrate_slot_barcodes(driver, scanner, settings, settings_path)
    for slot, z in slot_z.items():
        writer.writerow([f"Slot {slot}", "skipped" if z is None else z])


async def main(settings: PlateHotelSettings, settings_path: str, mode: str) -> None:
    # Find and connect to the Plate Hotel and barcode scanner over USB serial
    port = scan_port(vid=PLATEHOTEL_VID, pid=PLATEHOTEL_PID)
    scanner_port = scan_port(vid=BARCODE_SCANNER_VID, pid=BARCODE_SCANNER_PID)
    scanner = await RTScanner.create(scanner_port)
    print("Connected to Barcode Scanner")
    driver = await IncubatorPocDriver.create(port=port, loop=asyncio.get_event_loop())
    print("Connected to Platehotel")
    # Configure every motor before anything moves.
    await disable_stallguard(driver, ALL_AXES)
    await set_motor_currents(driver, settings, ALL_AXES)
    # Test results log, written to the folder the script is run from.
    csvfile_name = f"PlateHoltel_functional_test_log_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    csvfile = open(csvfile_name, "w", newline="")
    writer = csv.writer(csvfile)
    try:
        if mode in ("all", "functional"):
            await run_functional_test(driver, scanner, writer)
        if mode in ("all", "calibration"):
            await run_calibration(driver, scanner, settings, settings_path, writer)
        
        # Park at home, then release the motors so the axes can be moved by hand.
        await home(driver, ALL_AXES)
        await driver.disable_motors(
            [IncubatorPocAxis.X, IncubatorPocAxis.Z, IncubatorPocAxis.L]
        )

    except Exception:
        traceback.print_exc()
    finally:
        csvfile.close()
        print(f"Closing log file: {csvfile_name}")
        # Always release the serial ports, even if a step fails mid-test
        await driver.disconnect()
        print("Disconnected from Platehotel")
        await scanner.disconnect()
        print("Disconnected from Barcode Scanner")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--settings_file", type=str, default="PlateHotelSettings.json")
    parser.add_argument(
        "--mode",
        choices=["all", "functional", "calibration"],
        default="functional",
        help="functional: sensor check, barcode scanner check, home and jog. "
        "calibration: rack and slot barcode calibration. all: both.",
    )
    args = parser.parse_args()
    # The settings file is looked up next to this script, not in the current folder.
    settings_path = os.path.join(os.path.dirname(__file__), args.settings_file)
    settings = load_settings(settings_path)
    try:
        asyncio.run(main(settings, settings_path, args.mode))
    except KeyboardInterrupt:
        print("Keyboard interrupt")
    except Exception:
        traceback.print_exc()
