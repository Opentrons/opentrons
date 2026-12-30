from serial.tools.list_ports import comports
import json
from datetime import datetime
from pathlib import Path
import asyncio
import cv2
import numpy as np

from opentrons.drivers.barcode_scanner.rtscanner_driver import RTScanner

barcode_scanner_vid = 7851
barcode_scanne_pid = 61220


def get_scanner_port():
    ports = comports()
    for port in ports:
        if port.vid == barcode_scanner_vid and port.pid == barcode_scanne_pid:
            return port.device
    return None


def load_barcode_labels():
    with open("hardware_testing/drivers/barcode_scanner/barcode_labels.json", "r") as f:
        return json.load(f)


def evaluate_barcode(barcode: str, slot_number: int):
    barcode_labels = load_barcode_labels()
    if barcode in barcode_labels:
        return (barcode_labels[barcode], False)
    else:
        return ("Presence Check", True)


async def capture_images(
    *,
    scanner: RTScanner,
    count: int,
    output_dir: Path,
    prefix: str,
    trigger: bool,
    settle_s: float,
    delay_s: float,
    led: bool,
    led_ms: int,
) -> list[Path]:
    """Capture `count` JPEGs into `output_dir` and return the saved paths."""
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    saved: list[Path] = []

    if led:
        # ILLSCN makes the white LED fire on each scan trigger.
        await scanner.enable_scan_illumination()
        # Also light the LED explicitly so --no-trigger shots are lit too.
        await scanner.turn_on_illumination_led(led_ms)

    for i in range(1, count + 1):
        print(f"[{i}/{count}] Capturing...")
        if led:
            # Refresh the LED timer so long batches stay illuminated.
            await scanner.turn_on_illumination_led(led_ms)
        if trigger:
            await scanner.trigger_scan(settle_s)

        image_data = await scanner.fetch_image()
        out_path = output_dir / f"{prefix}_{stamp}_{i:04d}.jpg"
        out_path.write_bytes(image_data)
        saved.append(out_path)
        print(f"  Saved {out_path.name} ({len(image_data)} bytes)")

        if delay_s > 0 and i < count:
            await asyncio.sleep(delay_s)

    return saved


def _has_crosshair(image_data: bytes) -> bool:
    """Return True if the frame has a bright horizontal line of aimer dots."""
    img = cv2.imdecode(np.frombuffer(image_data, np.uint8), cv2.IMREAD_GRAYSCALE)
    bright = (img > float(np.median(img)) + 60).sum(axis=1)
    return bool(np.convolve(bright, np.ones(5), mode="same").max() > 150)


async def capture_aimer_images(
    *,
    scanner: RTScanner,
    count: int,
    output_dir: Path,
    prefix: str,
    dwell_s: float = 0.5,
    delay_s: float = 0.0,
    aimer: bool = True,
    attempts: int = 3,
) -> list[Path]:
    """Capture `count` BMPs showing the aiming crosshair into `output_dir`."""
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    saved: list[Path] = []

    for i in range(1, count + 1):
        print(f"[{i}/{count}] Capturing aimer image...")
        for attempt in range(1, attempts + 1):
            image_data = await scanner.capture_aimer_image(dwell_s=dwell_s, aimer=aimer)
            if not aimer or _has_crosshair(image_data):
                break
            print(f"  Crosshair not found (attempt {attempt}/{attempts})")
        out_path = output_dir / f"{prefix}_{stamp}_{i:04d}.bmp"
        out_path.write_bytes(image_data)
        saved.append(out_path)
        print(f"  Saved {out_path.name} ({len(image_data)} bytes)")

        if delay_s > 0 and i < count:
            await asyncio.sleep(delay_s)

    return saved
