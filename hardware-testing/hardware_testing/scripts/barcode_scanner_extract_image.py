"""Pull JPEG frames from an RT barcode scanner over serial.

By default takes many pictures into an output folder. Each shot optionally
triggers a scan first so the camera grabs a fresh frame instead of re-sending
the previous image.
"""

from __future__ import annotations

import argparse
import time
from datetime import datetime
from pathlib import Path

import serial

# RT scanner framing (same layout as rtscanner_commands / rtscanner_driver).
MENU_PREFIX = b"~\x010000"
MENU_SUFFIX = b";\x03"
TEMPORARY_WRITE = b"#"
ACK = b"\x06"
# Serial trigger (same as rtscanner_commands.scan_trigger).
SCAN_TRIGGER = b"\x1b1"
# Request latest image as full-ratio, high-quality JPEG.
IMGGET_CMD = b"\x7E\x010000#IMGGET0T0R2F3Q;\x03"
IMGGET_TAG = b"#IMGGET0T0R2F3Q"
# Keep the white LED on long enough to cover settle + image transfer.
DEFAULT_LED_MS = 3000


def read_exact(ser: serial.Serial, num_bytes: int) -> bytes:
    """Read exactly num_bytes from the serial port."""
    data = bytearray()
    while len(data) < num_bytes:
        chunk = ser.read(num_bytes - len(data))
        if not chunk:
            raise TimeoutError(
                f"Expected {num_bytes} bytes, received {len(data)} bytes"
            )
        data.extend(chunk)
    return bytes(data)


def send_menu_command(ser: serial.Serial, command: bytes) -> None:
    """Send a temporary menu command and wait for the ACK-framed reply."""
    payload = MENU_PREFIX + TEMPORARY_WRITE + command + MENU_SUFFIX
    ser.reset_input_buffer()
    ser.write(payload)
    ser.flush()
    reply = ser.read_until(MENU_SUFFIX)
    if MENU_SUFFIX not in reply or ACK not in reply:
        # Some firmware ACKs are flaky over image baud rates; keep going.
        print(f"  Warning: unexpected menu reply: {reply!r}")


def enable_scan_illumination(ser: serial.Serial) -> None:
    """Enable the white illumination LED for scan triggers (ILLSCN1)."""
    print("Enabling illumination LED during scans...")
    send_menu_command(ser, b"ILLSCN1")


def turn_on_illumination_led(ser: serial.Serial, duration_ms: int) -> None:
    """Turn the white illumination LED on for `duration_ms` (LEDONI)."""
    duration_ms = max(10, min(duration_ms, 3_600_000))
    send_menu_command(ser, b"LEDONI0C" + str(duration_ms).encode("ascii") + b"D")


def trigger_scan(ser: serial.Serial, settle_s: float) -> None:
    """Fire a scan so the camera captures a new frame, then wait briefly."""
    ser.reset_input_buffer()
    ser.write(SCAN_TRIGGER)
    ser.flush()
    # Drain any decode payload / terminator so it does not pollute IMGGET.
    time.sleep(settle_s)
    if ser.in_waiting:
        ser.read(ser.in_waiting)


def fetch_jpeg(ser: serial.Serial) -> bytes:
    """Request the latest camera image and return the JPEG bytes."""
    ser.reset_input_buffer()
    ser.write(IMGGET_CMD)
    ser.flush()

    header = ser.read_until(IMGGET_TAG)
    if not header.endswith(IMGGET_TAG):
        raise RuntimeError(f"Unexpected scanner response: {header!r}")

    length_bytes = read_exact(ser, 8)
    try:
        image_length = int(length_bytes.decode("ascii"), 16)
    except ValueError as exc:
        raise RuntimeError(f"Invalid image length: {length_bytes!r}") from exc

    image_data = read_exact(ser, image_length)
    if not image_data.startswith(b"\xFF\xD8"):
        raise RuntimeError("Image data does not have a JPEG signature.")
    if not image_data.endswith(b"\xFF\xD9"):
        raise RuntimeError("JPEG end marker not found.")
    return image_data


def capture_images(
    *,
    port: str,
    baud: int,
    timeout_s: float,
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

    with serial.Serial(port, baud, timeout=timeout_s) as ser:
        time.sleep(0.2)
        ser.reset_input_buffer()

        if led:
            # ILLSCN makes the white LED fire on each scan trigger.
            enable_scan_illumination(ser)
            # Also light the LED explicitly so --no-trigger shots are lit too.
            turn_on_illumination_led(ser, led_ms)

        for i in range(1, count + 1):
            print(f"[{i}/{count}] Capturing...")
            if led:
                # Refresh the LED timer so long batches stay illuminated.
                turn_on_illumination_led(ser, led_ms)
            if trigger:
                trigger_scan(ser, settle_s)

            image_data = fetch_jpeg(ser)
            out_path = output_dir / f"{prefix}_{stamp}_{i:04d}.jpg"
            out_path.write_bytes(image_data)
            saved.append(out_path)
            print(f"  Saved {out_path.name} ({len(image_data)} bytes)")

            if delay_s > 0 and i < count:
                time.sleep(delay_s)

    return saved


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--port",
        default="COM5",
        help="serial port (default COM5; Linux often /dev/ttyUSB0 or /dev/ttyACM0)",
    )
    parser.add_argument("--baud", type=int, default=115200, help="baud rate")
    parser.add_argument(
        "--timeout",
        type=float,
        default=5.0,
        help="serial read timeout in seconds (default 5)",
    )
    parser.add_argument(
        "--count",
        type=int,
        default=50,
        help="number of pictures to take (default 50)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("scanner_images"),
        help="folder for JPEGs (default ./scanner_images)",
    )
    parser.add_argument(
        "--prefix",
        default="scanner",
        help="filename prefix (default scanner)",
    )
    parser.add_argument(
        "--no-trigger",
        action="store_true",
        help="do not fire a scan before each image (reuses the last frame)",
    )
    parser.add_argument(
        "--settle",
        type=float,
        default=0.35,
        help="seconds to wait after a scan trigger before IMGGET (default 0.35)",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.1,
        help="seconds to wait between pictures (default 0.1)",
    )
    parser.add_argument(
        "--no-led",
        action="store_true",
        help="do not turn on the white illumination LED",
    )
    parser.add_argument(
        "--led-ms",
        type=int,
        default=DEFAULT_LED_MS,
        help=f"how long to keep the LED on per shot, ms (default {DEFAULT_LED_MS})",
    )
    return parser


def main() -> None:
    args = build_parser().parse_args()
    if args.count < 1:
        raise SystemExit("--count must be at least 1")

    saved = capture_images(
        port=args.port,
        baud=args.baud,
        timeout_s=args.timeout,
        count=args.count,
        output_dir=args.output_dir,
        prefix=args.prefix,
        trigger=not args.no_trigger,
        settle_s=args.settle,
        delay_s=args.delay,
        led=not args.no_led,
        led_ms=args.led_ms,
    )
    print(f"Done. Saved {len(saved)} image(s) to {args.output_dir.resolve()}")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        raise SystemExit(f"ERROR: {error}") from error
