"""Calibrate distance estimation from the barcode scanner's aiming crosshair.

The aiming laser sits slightly offset from the camera, so its crosshair shifts
across the image as the distance to the target changes. This script captures
the crosshair at known X-axis positions and fits a triangulation curve that
maps the crosshair's pixel position back to a distance.

Run with --hardware to capture new images. Without it, the script reuses the
images already saved in ./images.
"""

import argparse
import asyncio
import os
import traceback
from pathlib import Path

import cv2
import numpy as np
from scipy.optimize import curve_fit

from hardware_testing.drivers.barcode_scanner import barcode_scanner_helpers
from hardware_testing.drivers.incubator_poc import IncubatorPocDriver
from hardware_testing.drivers.incubator_poc.platehotel_config import (
    PlateHotelSettings,
    load_settings,
)
from hardware_testing.drivers.incubator_poc.platehotel_life_test_w_scanner import (
    disable_stallguard,
    home,
    scan_port,
    set_motor_currents,
)
from hardware_testing.drivers.incubator_poc.types import IncubatorPocAxis
from opentrons.drivers.barcode_scanner.rtscanner_driver import RTScanner

# Plate hotel axes configured and homed before a hardware run.
ALL_AXES = [
    IncubatorPocAxis.X,
    IncubatorPocAxis.L,
    IncubatorPocAxis.Z,
]

# USB identifiers of the plate hotel controller.
PLATEHOTEL_PID = 61220
PLATEHOTEL_VID = 1155

# Folder, relative to the working directory, that holds the calibration images.
IMAGES_FOLDER = Path("images")
# Frames dimmer than this are assumed to have no visible crosshair.
MIN_CROSSHAIR_BRIGHTNESS = 80
# Distance from the X-axis home position to the target, in mm.
X_OFFSET_MM = 370.0

def get_led_x(image_path: Path, threshold_offset: int = 15) -> float:
    """Find the sub-pixel X-coordinate of the crosshair's vertical line."""
    # Load the frame as a single grayscale channel (0-255).
    raw = cv2.imread(str(image_path), cv2.IMREAD_GRAYSCALE)
    if raw is None:
        raise FileNotFoundError(f"Could not read {image_path}")
    img = raw.astype(np.float32)
    if img.max() < MIN_CROSSHAIR_BRIGHTNESS:
        raise ValueError(f"No crosshair detected in {image_path.name}.")

    # Subtract the background and cap each pixel so a few saturated dots
    # cannot dominate the result.
    signal = np.clip(img - (np.median(img) + threshold_offset), 0, 80)
    # Smooths the row and column profiles over 5 pixels so each crosshair
    # line forms a single peak.
    kernel = np.ones(5)

    # Remove the horizontal crosshair line before locating the vertical one.
    row = int(np.convolve(signal.sum(axis=1), kernel, mode="same").argmax())
    signal[max(row - 10, 0) : row + 11] = 0

    # The vertical line shows up as the brightest column in this profile.
    profile = signal.sum(axis=0)
    peak = int(np.convolve(profile, kernel, mode="same").argmax())

    # Sub-pixel center of mass around the peak column.
    lo, hi = max(peak - 4, 0), min(peak + 5, len(profile))
    weights = profile[lo:hi]
    return float((np.arange(lo, hi) * weights).sum() / weights.sum())


def triangulation_model(
    p: np.ndarray | float, k: float, p0: float, z_offset: float
) -> np.ndarray | float:
    """Inverse optical triangulation model: Z = k / (p - p0) + z_offset.

    p is the crosshair's pixel position, k scales the curve, p0 is the pixel
    position at infinite range, and z_offset shifts the result onto the
    X-axis coordinate system.
    """
    # Guard against division by zero during curve_fit optimization steps.
    denom = p - p0
    denom = np.where(np.abs(denom) < 1e-6, 1e-6, denom)
    return (k / denom) + z_offset

def estimate_initial_guesses(pixels: np.ndarray, distances: np.ndarray):
    """Build starting values and bounds for the triangulation curve fit.

    Returns ([k, p0, z_offset], (lower_bounds, upper_bounds)) for curve_fit.
    This assumes larger distances move the scanner closer to the target, so
    p0 lies beyond the pixel measured at the smallest distance.
    """
    # Sort by distance so index 0 is closest and -1 is farthest
    order = np.argsort(distances)
    p1, p2 = pixels[order[0]], pixels[order[-1]]
    d1, d2 = distances[order[0]], distances[order[-1]]

    # Width of the measured pixel range, used to offset the p0 guess.
    pixel_span = max(np.ptp(pixels), 1.0)

    # 1. Place p0 outside the pixel range on the near-distance side
    # The bounds keep p0 outside the measured range so the curve's
    # asymptote can never fall between the calibration points.
    if p2 > p1:
        # Pixel position increases with distance, so p0 is below the range.
        p0_guess = pixels.min() - pixel_span
        bounds = ([-np.inf, -np.inf, -np.inf], [np.inf, pixels.min() - 1e-3, np.inf])
    else:
        # Pixel position decreases with distance, so p0 is above the range.
        p0_guess = pixels.max() + pixel_span
        bounds = ([-np.inf, pixels.max() + 1e-3, -np.inf], [np.inf, np.inf, np.inf])

    # 2. Estimate k from the two endpoints
    # Subtracting the model at both endpoints cancels z_offset:
    # d2 - d1 = k * (1 / (p2 - p0) - 1 / (p1 - p0)).
    denom = (1.0 / (p2 - p0_guess)) - (1.0 / (p1 - p0_guess))
    k_guess = (d2 - d1) / denom

    # 3. Anchor z_offset to the first calibration point
    # Solve the model for z_offset so the curve passes through (p1, d1).
    z_offset_guess = d1 - (k_guess / (p1 - p0_guess))

    return [k_guess, p0_guess, z_offset_guess], bounds

def fit_triangulation_curve(
    measured_pixels: np.ndarray, known_distances_mm: np.ndarray
) -> tuple[float, float, float]:
    """Fit the triangulation curve and return (k, p0, z_offset)."""
    measured_pixels = np.asarray(measured_pixels, dtype=np.float64)
    known_distances_mm = np.asarray(known_distances_mm, dtype=np.float64)
    # Start the optimizer near a plausible solution to help it converge.
    initial_guesses, bounds = estimate_initial_guesses(measured_pixels, known_distances_mm)

    try:
        # Least-squares fit of the model parameters to the calibration data.
        params, _ = curve_fit(
            triangulation_model,
            measured_pixels,
            known_distances_mm,
            p0=initial_guesses,
            bounds=bounds,
            maxfev=10000,
        )
    except RuntimeError:
        # curve_fit raises RuntimeError when it fails to converge.
        raise RuntimeError("Could not fit the triangulation curve.")

    return params


async def hardware_setup(
    settings: PlateHotelSettings,
) -> tuple[RTScanner, IncubatorPocDriver]:
    """Connect to the scanner and plate hotel, then home all axes."""
    # Find and open the barcode scanner's serial port.
    scanner_port = barcode_scanner_helpers.get_scanner_port()
    scanner = await RTScanner.create(scanner_port)
    # Find and open the plate hotel controller's serial port.
    platehotel_port = scan_port(vid=PLATEHOTEL_VID, pid=PLATEHOTEL_PID)
    platehotel = await IncubatorPocDriver.create(
        port=platehotel_port, loop=asyncio.get_event_loop()
    )
    print("Connected to Platehotel")
    await platehotel.get_device_info()
    # Configure the motors and establish the home position of every axis.
    await disable_stallguard(platehotel, ALL_AXES)
    await set_motor_currents(platehotel, settings, ALL_AXES)
    await home(platehotel, ALL_AXES)

    # Apply the scanner's default settings.
    await scanner.connect()
    print(f"Scanner connected to {scanner.get_device_info().serial}")
    await scanner.set_scan_timeout(500)
    print("Scan timeout set to 500ms")

    return scanner, platehotel


async def measure_distances(
    scanner: RTScanner, platehotel: IncubatorPocDriver, test_distances: list[float]
) -> list[tuple[float, list[Path]]]:
    """Capture one crosshair image at each X-axis position."""
    distances = []

    # Rotate the L axis so the scanner faces the target.
    await platehotel.move_to_position(IncubatorPocAxis.L, 90)
    for distance in test_distances:
        # The X axis travels in the negative direction from home.
        await platehotel.move_to_position(IncubatorPocAxis.X, -distance)
        # Capture a frame with the aiming crosshair visible.
        saved = await barcode_scanner_helpers.capture_aimer_images(
            scanner=scanner,
            count=1,
            output_dir=IMAGES_FOLDER,
            prefix=f"{distance:.1f}_mm",
            dwell_s=1.0,
            delay_s=0.5,
        )
        distances.append((distance, saved))
    return distances


async def main():
    """Collect or load calibration images, fit the curve, and test it."""
    test_distances = settings.test_distances_mm

    # Only touch the hardware when asked to capture a new image set.
    if args.hardware:
        scanner, platehotel = await hardware_setup(settings)
        await measure_distances(scanner, platehotel, test_distances)
        await scanner.disconnect()
        await platehotel.disconnect()

    # Images are paired with test_distances in capture order, so the folder
    # should contain exactly one image per distance.
    sorted_images = sorted(
        (
            f
            for f in IMAGES_FOLDER.iterdir()
            if f.is_file() and f.suffix.lower() == ".bmp"
        ),
        key=lambda f: f.stat().st_mtime,
    )
    # Measure the crosshair's horizontal position in every image.
    measured_pixels = np.array([get_led_x(image) for image in sorted_images])
    known_distances_mm = np.array(test_distances)
    for pixel, distance in zip(measured_pixels, known_distances_mm):
        print(f"Distance: {distance:.2f} mm, Measured Pixel: {pixel:.2f}")

    # params holds the fitted (k, p0, z_offset).
    params = fit_triangulation_curve(
        measured_pixels, known_distances_mm
    )
    # Difference between the fitted and known distance at each point.
    residuals = (
        triangulation_model(measured_pixels, params[0], params[1], params[2])
        - known_distances_mm
    )
    print(
        f"Calibrated Constants -> k: {params[0]:.2f}, p0: {params[1]:.2f}, z_offset: {params[2]:.2f}"
    )
    print(f"Fit RMS error: {np.sqrt(np.mean(residuals**2)):.2f} mm")

    # Interactively convert pixel positions to distances until interrupted.
    while True:
        new_pixel_x = float(input("Enter the pixel x coordinate: "))
        estimated_distance_mm = triangulation_model(
            new_pixel_x, params[0], params[1], params[2]
        )
        # Convert the X-axis travel into the remaining distance to the target.
        actual_distance_mm = X_OFFSET_MM - estimated_distance_mm
        print(
            f"Estimated Distance: {estimated_distance_mm:.2f} mm, "
            f"actual distance: {actual_distance_mm:.2f} mm"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--settings_file", type=str, default="../incubator_poc/PlateHotelSettings.json"
    )
    parser.add_argument(
        "--hardware",
        action="store_true",
        help="Capture new images with the plate hotel and scanner.",
    )
    args = parser.parse_args()
    # Resolve the settings path relative to this script's directory.
    settings = load_settings(
        os.path.join(os.path.dirname(__file__), args.settings_file)
    )
    print(f"Settings: {settings}")
    try:
        asyncio.run(main())
    except asyncio.CancelledError:
        print("Cancelled")
    except Exception:
        traceback.print_exc()
    except KeyboardInterrupt:
        print("Keyboard interrupt")
