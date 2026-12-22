"""Barcode scanner boundary search.

Finds the X, Y and Z limits of the region in which the barcode scanner can
read a barcode, using a bracket-then-bisect search instead of scanning the
whole volume.

For each axis and each direction (+X, -X, +Y, -Y, +Z, -Z), starting from a
position where the barcode is known to be readable and with the other two axes
held at that position:

1. EXPAND: step outward by --coarse-step until the scan fails (or a travel
   limit is reached). This gives an interval [last success, first failure].
2. REFINE: bisect that interval until it is smaller than --tolerance.
3. CONFIRM: a failure is only accepted as a real boundary if it fails again
   with extra attempts AND the next coarse step beyond it also fails. If
   either check succeeds, the failure was an intermittent misread and the
   search continues outward.

A failed read never counts as "outside the region" on its own: every position
gets 1 + --retries scan attempts before it is classified as unsuccessful.

Outputs (in --output-dir):
    *_attempts.csv  one row per scanner call: position, response, attempt number
    *_summary.json  per-position results, boundaries, counts, barcode coordinates

The search logic (BoundarySearch) has no hardware imports, so it can be tested
with a fake scanner. Robot code is only imported when running on a robot or
with --simulate.

Example:
    python -m hardware_testing.scripts.barcode_boundary_search \\
        --mount left --start-x 150 --start-y 100 --start-z 180
    python -m hardware_testing.scripts.barcode_boundary_search --simulate
"""

import argparse
import asyncio
import csv
import json
import random
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

AXIS_NAMES = ("x", "y", "z")
EPS = 1e-9

# Simulation only: the fake detectable region is centered this far from the
# start position so the estimated center is not trivially the start.
SIM_CENTER_OFFSET = (2.0, -1.5, 1.0)
SIM_START = (200.0, 150.0, 150.0)
SIM_BARCODE = "SIMULATED-BARCODE"


class MoveOutOfBounds(Exception):
    """A move function raises this when the target is outside the robot's limits."""


class StartPositionError(RuntimeError):
    """The barcode could not be read at the start position."""


@dataclass(frozen=True)
class Position:
    """A deck-coordinate position in mm."""

    x: float
    y: float
    z: float

    def get(self, axis: str) -> float:
        """Return the value of one axis ("x", "y" or "z")."""
        return float(getattr(self, axis))

    def with_axis(self, axis: str, value: float) -> "Position":
        """Return a copy with one axis replaced (rounded to avoid float noise)."""
        return replace(self, **{axis: round(value, 4)})


MoveFn = Callable[[Position], Awaitable[None]]
ScanFn = Callable[[Position], Awaitable[Optional[str]]]
ReadPositionFn = Callable[[], Awaitable[Position]]


def is_barcode_detected(response: Optional[str]) -> bool:
    """Convert a scanner response to a Boolean.

    True for a non-empty barcode string; False for None or an empty
    (or whitespace-only) response.
    """
    return isinstance(response, str) and response.strip() != ""


@dataclass
class SearchConfig:
    """Tunable search parameters."""

    retries: int = 3  # extra attempts at the same position after the first failure
    retry_delay_s: float = 0.25
    settle_time_s: float = 0.25  # wait after each move before scanning
    coarse_step_mm: float = 5.0
    tolerance_mm: float = 0.5  # stop refining when the interval is smaller than this
    max_travel_mm: Dict[str, float] = field(
        default_factory=lambda: {"x": 25.0, "y": 25.0, "z": 25.0}
    )
    confirm_attempts: Optional[int] = None  # default: 2 * (retries + 1)
    max_confirm_rounds: int = 3
    beyond_check: bool = True

    def __post_init__(self) -> None:
        if self.retries < 0:
            raise ValueError("retries must be >= 0")
        if self.coarse_step_mm <= 0 or self.tolerance_mm <= 0:
            raise ValueError("coarse step and tolerance must be > 0")
        if any(self.max_travel_mm.get(a, 0) <= 0 for a in AXIS_NAMES):
            raise ValueError("max travel must be > 0 for x, y and z")

    @property
    def attempts_per_position(self) -> int:
        """Scanner calls made at a position before it is called a failure."""
        return self.retries + 1

    @property
    def confirm_attempts_per_position(self) -> int:
        """Scanner calls made when re-checking a suspected boundary."""
        if self.confirm_attempts is not None:
            return max(1, self.confirm_attempts)
        return 2 * self.attempts_per_position


@dataclass
class ProbeResult:
    """Outcome of scanning at one position (including all retries)."""

    probe_id: int
    timestamp: str
    phase: str
    axis: Optional[str]
    direction: Optional[str]
    target: Position  # commanded position
    measured: Position  # position read back from the robot
    detected: bool
    barcode: Optional[str]
    attempts: int  # scanner calls made (attempt that succeeded, or total if failed)


@dataclass
class DirectionResult:
    """Boundary found along one axis in one direction."""

    axis: str
    direction: str  # "+" or "-"
    last_success: float  # detectable boundary (last position where a barcode was read)
    first_failure: Optional[float]  # first position confirmed as unsuccessful
    limit_reason: Optional[str]  # set if search stopped at a limit, not a failure
    confirmed: bool  # False if confirmation kept finding intermittent misses


@dataclass
class SearchResults:
    """Everything the search found."""

    barcode: str
    start_detection: Position
    bounds: Dict[str, Tuple[float, float]]
    center: Position
    directions: List[DirectionResult]
    successful_scans: int
    unsuccessful_scans: int
    successful_positions: int
    unsuccessful_positions: int
    total_moves: int
    barcode_positions: Dict[str, List[Position]]


ATTEMPT_COLUMNS = [
    "timestamp",
    "probe_id",
    "phase",
    "axis",
    "direction",
    "target_x",
    "target_y",
    "target_z",
    "x",
    "y",
    "z",
    "attempt",
    "detected",
    "barcode",
]


class ScanLogger:
    """Writes one CSV row per scanner call, flushed immediately.

    Flushing every row means the log survives a Ctrl+C or a crash mid-search.
    """

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._file = open(path, "w", newline="")
        self._writer = csv.writer(self._file)
        self._writer.writerow(ATTEMPT_COLUMNS)
        self._file.flush()

    def log_attempt(
        self,
        probe_id: int,
        timestamp: str,
        phase: str,
        axis: Optional[str],
        direction: Optional[str],
        target: Position,
        measured: Position,
        attempt: int,
        response: Optional[str],
        detected: bool,
    ) -> None:
        """Record one scanner call."""
        self._writer.writerow(
            [
                timestamp,
                probe_id,
                phase,
                axis or "",
                direction or "",
                target.x,
                target.y,
                target.z,
                measured.x,
                measured.y,
                measured.z,
                attempt,
                detected,
                (response or "").strip(),
            ]
        )
        self._file.flush()

    def close(self) -> None:
        """Close the file."""
        self._file.close()


def _now() -> str:
    return datetime.now().isoformat(timespec="milliseconds")


class BoundarySearch:
    """Bracket-and-bisect search for the scanner's detectable region."""

    def __init__(
        self,
        move: MoveFn,
        scan: ScanFn,
        read_position: ReadPositionFn,
        config: SearchConfig,
        start: Position,
        logger: Optional[ScanLogger] = None,
        verbose: bool = True,
    ) -> None:
        self._move = move
        self._scan = scan
        self._read_position = read_position
        self.cfg = config
        self.start = start
        self._logger = logger
        self._verbose = verbose

        self.current: Optional[Position] = None
        self.total_moves = 0
        self.successful_scans = 0
        self.unsuccessful_scans = 0
        # Every position probe in order. Successful probes are never overwritten.
        self.probes: List[ProbeResult] = []
        # barcode -> every position where it was read.
        self.barcode_positions: Dict[str, List[Position]] = {}
        self.last_success: Optional[Position] = None  # most recent successful position

    # ------------------------------------------------------------------ helpers

    def _say(self, message: str) -> None:
        if self._verbose:
            print(message)

    async def _go_to(self, target: Position) -> None:
        """Move to `target` (skipped, and not counted, if already there)."""
        if target == self.current:
            return
        await self._move(target)
        self.total_moves += 1
        self.current = target
        if self.cfg.settle_time_s > 0:
            await asyncio.sleep(self.cfg.settle_time_s)

    async def _probe(
        self,
        target: Position,
        phase: str,
        axis: Optional[str] = None,
        sign: int = 0,
        attempts: Optional[int] = None,
    ) -> ProbeResult:
        """Move to `target` and scan until a barcode is read or attempts run out."""
        await self._go_to(target)
        measured = await self._read_position()
        direction = None if sign == 0 else ("+" if sign > 0 else "-")
        max_attempts = attempts or self.cfg.attempts_per_position
        probe_id = len(self.probes) + 1

        barcode: Optional[str] = None
        used = 0
        for used in range(1, max_attempts + 1):
            response = await self._scan(target)
            detected = is_barcode_detected(response)
            if self._logger:
                self._logger.log_attempt(
                    probe_id,
                    _now(),
                    phase,
                    axis,
                    direction,
                    target,
                    measured,
                    used,
                    response,
                    detected,
                )
            if detected:
                self.successful_scans += 1
                barcode = str(response).strip()
                break
            self.unsuccessful_scans += 1
            if used < max_attempts and self.cfg.retry_delay_s > 0:
                await asyncio.sleep(self.cfg.retry_delay_s)

        result = ProbeResult(
            probe_id=probe_id,
            timestamp=_now(),
            phase=phase,
            axis=axis,
            direction=direction,
            target=target,
            measured=measured,
            detected=barcode is not None,
            barcode=barcode,
            attempts=used,
        )
        self.probes.append(result)
        if barcode is not None:
            self.barcode_positions.setdefault(barcode, []).append(measured)
            self.last_success = target
        label = f"{direction or ''}{(axis or '').upper()}"
        status = f"OK {barcode}" if barcode is not None else "no barcode"
        self._say(
            f"[{phase:<7}] {label:<3} x={target.x:8.2f} y={target.y:8.2f} "
            f"z={target.z:8.2f}  {status}  (attempts={used})"
        )
        return result

    def _remaining_travel(self, axis: str, sign: int, from_value: float) -> float:
        """Distance left before the travel limit, going `sign` from `from_value`."""
        limit = self.start.get(axis) + sign * self.cfg.max_travel_mm[axis]
        return (limit - from_value) * sign

    # ------------------------------------------------------- per-direction steps

    async def _expand(
        self, axis: str, sign: int, good: float
    ) -> Tuple[float, Optional[float], Optional[str]]:
        """Step outward until a scan fails or a limit is hit.

        Returns (last_good, first_fail, limit_reason). Exactly one of
        first_fail / limit_reason is not None.
        """
        while True:
            remaining = self._remaining_travel(axis, sign, good)
            if remaining <= EPS:
                return good, None, "max travel"
            candidate = round(good + sign * min(self.cfg.coarse_step_mm, remaining), 4)
            try:
                result = await self._probe(
                    self.start.with_axis(axis, candidate), "expand", axis, sign
                )
            except MoveOutOfBounds:
                self._say(f"  {axis.upper()}={candidate}: outside robot travel limits")
                return good, None, "robot travel limit"
            if not result.detected:
                return good, candidate, None
            good = candidate

    async def _refine(
        self, axis: str, sign: int, good: float, fail: float
    ) -> Tuple[float, float]:
        """Bisect [good, fail] until it is smaller than the tolerance."""
        while abs(fail - good) >= self.cfg.tolerance_mm:
            mid = round((good + fail) / 2, 4)
            result = await self._probe(
                self.start.with_axis(axis, mid), "refine", axis, sign
            )
            if result.detected:
                good = mid
            else:
                fail = mid
        return good, fail

    async def _confirm_failure(
        self, axis: str, sign: int, fail: float
    ) -> Optional[float]:
        """Check that a failure is a real boundary and not a misread.

        Returns None if the failure is confirmed. Otherwise returns a position
        where the barcode WAS read, from which the search should continue.
        """
        again = await self._probe(
            self.start.with_axis(axis, fail),
            "confirm",
            axis,
            sign,
            attempts=self.cfg.confirm_attempts_per_position,
        )
        if again.detected:
            self._say("  failure was intermittent; continuing outward")
            return fail

        if self.cfg.beyond_check:
            remaining = self._remaining_travel(axis, sign, fail)
            if remaining > EPS:
                beyond = round(fail + sign * min(self.cfg.coarse_step_mm, remaining), 4)
                try:
                    result = await self._probe(
                        self.start.with_axis(axis, beyond), "beyond", axis, sign
                    )
                except MoveOutOfBounds:
                    return None
                if result.detected:
                    self._say("  barcode read beyond the failure; continuing outward")
                    return beyond
        return None

    async def _search_direction(self, axis: str, sign: int) -> DirectionResult:
        """Find the boundary along one axis in one direction."""
        direction = "+" if sign > 0 else "-"
        self._say(f"\n--- searching {direction}{axis.upper()} ---")
        await self._go_to(self.start)

        good = self.start.get(axis)
        confirm_rounds = 0
        while True:
            good, fail, limit_reason = await self._expand(axis, sign, good)
            if fail is None:
                return DirectionResult(axis, direction, good, None, limit_reason, True)

            good, fail = await self._refine(axis, sign, good, fail)
            continue_from = await self._confirm_failure(axis, sign, fail)
            if continue_from is None:
                return DirectionResult(axis, direction, good, fail, None, True)

            good = continue_from
            confirm_rounds += 1
            if confirm_rounds >= self.cfg.max_confirm_rounds:
                self._say("  too many intermittent failures; boundary not confirmed")
                return DirectionResult(axis, direction, good, fail, None, False)

    # ---------------------------------------------------------------------- run

    async def run(self) -> SearchResults:
        """Run the full search and return the results."""
        self._say(f"Moving to start position {self.start}")
        start_probe = await self._probe(
            self.start,
            "start",
            attempts=self.cfg.confirm_attempts_per_position,
        )
        if not start_probe.detected or start_probe.barcode is None:
            raise StartPositionError(
                f"No barcode could be read at the start position {self.start} "
                f"after {start_probe.attempts} attempts. Move the start position "
                "to where the barcode is readable and try again."
            )
        barcode = start_probe.barcode

        directions: List[DirectionResult] = []
        for axis in AXIS_NAMES:
            for sign in (+1, -1):
                directions.append(await self._search_direction(axis, sign))
        await self._go_to(self.start)  # leave the robot where it started

        bounds: Dict[str, Tuple[float, float]] = {}
        for axis in AXIS_NAMES:
            low = next(d for d in directions if d.axis == axis and d.direction == "-")
            high = next(d for d in directions if d.axis == axis and d.direction == "+")
            bounds[axis] = (low.last_success, high.last_success)
        center = Position(
            *[round((bounds[a][0] + bounds[a][1]) / 2, 4) for a in AXIS_NAMES]
        )

        return SearchResults(
            barcode=barcode,
            start_detection=start_probe.measured,
            bounds=bounds,
            center=center,
            directions=directions,
            successful_scans=self.successful_scans,
            unsuccessful_scans=self.unsuccessful_scans,
            successful_positions=sum(1 for p in self.probes if p.detected),
            unsuccessful_positions=sum(1 for p in self.probes if not p.detected),
            total_moves=self.total_moves,
            barcode_positions=self.barcode_positions,
        )


# --------------------------------------------------------------------- reporting


def print_report(results: SearchResults) -> None:
    """Print the final summary."""
    print("\n================ RESULTS ================")
    print(f"1. Decoded barcode: {results.barcode}")
    sd = results.start_detection
    print(f"2. Detection coordinates: x={sd.x:.2f} y={sd.y:.2f} z={sd.z:.2f}")
    for number, axis in zip((3, 4, 5), AXIS_NAMES):
        low, high = results.bounds[axis]
        notes = [
            f"{d.direction}{axis.upper()} stopped at {d.limit_reason}"
            if d.limit_reason
            else f"{d.direction}{axis.upper()} boundary not confirmed"
            for d in results.directions
            if d.axis == axis and (d.limit_reason or not d.confirmed)
        ]
        suffix = f"  ({'; '.join(notes)})" if notes else ""
        print(
            f"{number}. {axis.upper()} min/max: {low:.2f} / {high:.2f}  "
            f"(range {high - low:.2f} mm){suffix}"
        )
    c = results.center
    print(f"6. Estimated center: x={c.x:.2f} y={c.y:.2f} z={c.z:.2f}")
    print(
        f"7. Scans: {results.successful_scans} successful, "
        f"{results.unsuccessful_scans} unsuccessful "
        f"(positions: {results.successful_positions} detected, "
        f"{results.unsuccessful_positions} not detected)"
    )
    print(f"8. Total robot movements: {results.total_moves}")
    others = [b for b in results.barcode_positions if b != results.barcode]
    if others:
        print(f"WARNING: other barcodes were also read: {others}")
    print(
        f"Barcode '{results.barcode}' read at "
        f"{len(results.barcode_positions.get(results.barcode, []))} positions."
    )


def write_summary(
    path: Path, results: SearchResults, search: BoundarySearch, args: Dict[str, Any]
) -> None:
    """Write the full results and every position probe to JSON."""
    data = {
        "arguments": args,
        "results": asdict(results),
        "positions": [asdict(p) for p in search.probes],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        json.dump(data, f, indent=2)


# ------------------------------------------------------------------- simulation


class SimulatedScanner:
    """Software stand-in for the scanner, used with --simulate.

    Reads succeed inside a box centered near the start position. Reads inside
    the box fail at random with probability `miss_rate`, to exercise the
    retry and confirmation logic.
    """

    def __init__(
        self,
        center: Position,
        half_width: Tuple[float, float, float],
        miss_rate: float,
        seed: Optional[int],
    ) -> None:
        self._center = center
        self._half_width = half_width
        self._miss_rate = miss_rate
        self._rng = random.Random(seed)

    async def scan(self, position: Position) -> Optional[str]:
        """Return a fake barcode if `position` is inside the region."""
        inside = all(
            abs(position.get(a) - self._center.get(a)) <= hw
            for a, hw in zip(AXIS_NAMES, self._half_width)
        )
        if inside and self._rng.random() >= self._miss_rate:
            return SIM_BARCODE
        return None


# --------------------------------------------------------------------- hardware


class OT3Hardware:
    """Adapts an OT3API to the move / scan / read-position functions."""

    # Robot imports are inside the methods so the search logic above can be
    # imported (and tested) on a machine without the opentrons packages.

    def __init__(self, api: Any, mount: Any, speed: Optional[float]) -> None:
        self._api = api
        self._mount = mount
        self._speed = speed

    @classmethod
    async def create(
        cls, mount_name: str, speed: Optional[float], simulate: bool
    ) -> "OT3Hardware":
        """Build the hardware API, then cache instruments and home."""
        from opentrons.hardware_control.types import OT3Mount
        from hardware_testing.opentrons_api import helpers_ot3

        mount = OT3Mount.LEFT if mount_name == "left" else OT3Mount.RIGHT
        api = await helpers_ot3.build_async_ot3_hardware_api(
            is_simulating=simulate, use_defaults=True
        )
        await api.cache_instruments()
        if not simulate and not api.attached_peripherals:
            raise RuntimeError("No barcode scanner is attached to the robot.")
        await api.home()
        return cls(api, mount, speed)

    async def move(self, position: Position) -> None:
        """Move the mount to an absolute deck position."""
        from opentrons.hardware_control.errors import OutOfBoundsMove
        from opentrons.types import Point

        try:
            await self._api.move_to(
                mount=self._mount,
                abs_position=Point(position.x, position.y, position.z),
                speed=self._speed,
            )
        except OutOfBoundsMove as e:
            raise MoveOutOfBounds(str(e)) from e

    async def scan(self, _position: Position) -> Optional[str]:
        """Trigger one scan on the attached barcode scanner."""
        scanner = self._api.attached_peripherals[0]
        result: Optional[str] = await scanner.scan_barcode()
        return result

    async def read_position(self) -> Position:
        """Read the mount's encoder position in deck coordinates."""
        from opentrons.hardware_control.types import Axis, CriticalPoint

        encoder = await self._api.encoder_current_position(
            mount=self._mount, critical_point=CriticalPoint.NOZZLE, refresh=True
        )
        return Position(
            x=round(encoder[Axis.X], 4),
            y=round(encoder[Axis.Y], 4),
            z=round(encoder[Axis.by_mount(self._mount)], 4),
        )


# ------------------------------------------------------------------------- main


def _default_output_dir() -> Path:
    """Use the robot's data directory when present, otherwise a local folder."""
    robot_dir = Path("/data/barcode_data")
    return robot_dir if robot_dir.parent.exists() else Path("barcode_data")


def build_arg_parser() -> argparse.ArgumentParser:
    """Build the command line parser."""
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument(
        "--simulate", action="store_true", help="simulated robot and scanner"
    )
    p.add_argument("--mount", choices=["left", "right"], default="left")
    for axis in AXIS_NAMES:
        p.add_argument(
            f"--start-{axis}",
            type=float,
            default=None,
            help=f"deck {axis.upper()} (mm) of a position where the barcode is readable",
        )
    p.add_argument(
        "--retries", type=int, default=3, help="retries per position (default 3)"
    )
    p.add_argument(
        "--retry-delay", type=float, default=0.25, help="seconds between retries"
    )
    p.add_argument(
        "--settle-time", type=float, default=0.25, help="seconds to wait after a move"
    )
    p.add_argument(
        "--coarse-step", type=float, default=5.0, help="expansion step in mm"
    )
    p.add_argument(
        "--tolerance", type=float, default=0.5, help="boundary tolerance in mm"
    )
    p.add_argument(
        "--max-travel",
        type=float,
        default=25.0,
        help="max distance from the start in each direction, mm (default 25)",
    )
    for axis in AXIS_NAMES:
        p.add_argument(
            f"--max-travel-{axis}",
            type=float,
            default=None,
            help=f"override --max-travel for {axis.upper()}",
        )
    p.add_argument(
        "--confirm-attempts",
        type=int,
        default=None,
        help="attempts when re-checking a suspected boundary (default 2 x (retries + 1))",
    )
    p.add_argument("--max-confirm-rounds", type=int, default=3)
    p.add_argument(
        "--no-beyond-check",
        action="store_true",
        help="do not scan one step past a confirmed failure",
    )
    p.add_argument("--speed", type=float, default=None, help="move speed in mm/s")
    p.add_argument("--output-dir", type=Path, default=None)
    p.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    p.add_argument(
        "--sim-region",
        type=float,
        nargs=3,
        metavar=("HX", "HY", "HZ"),
        default=(8.0, 10.0, 6.0),
        help="--simulate: half-widths of the fake detectable region, mm",
    )
    p.add_argument(
        "--sim-miss-rate", type=float, default=0.1, help="--simulate: random miss rate"
    )
    p.add_argument("--sim-seed", type=int, default=None, help="--simulate: random seed")
    return p


def _resolve_start(
    args: argparse.Namespace, parser: argparse.ArgumentParser
) -> Position:
    given = [getattr(args, f"start_{a}") for a in AXIS_NAMES]
    if all(v is not None for v in given):
        return Position(*given)
    if args.simulate and all(v is None for v in given):
        return Position(*SIM_START)
    parser.error(
        "--start-x, --start-y and --start-z are all required (unless --simulate)"
    )
    raise AssertionError  # parser.error exits


async def _run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    start = _resolve_start(args, parser)
    config = SearchConfig(
        retries=args.retries,
        retry_delay_s=args.retry_delay,
        settle_time_s=args.settle_time,
        coarse_step_mm=args.coarse_step,
        tolerance_mm=args.tolerance,
        max_travel_mm={
            a: (getattr(args, f"max_travel_{a}") or args.max_travel) for a in AXIS_NAMES
        },
        confirm_attempts=args.confirm_attempts,
        max_confirm_rounds=args.max_confirm_rounds,
        beyond_check=not args.no_beyond_check,
    )

    output_dir = args.output_dir or _default_output_dir()
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    base = f"barcode_boundary_{args.mount}_{stamp}"
    attempts_csv = output_dir / f"{base}_attempts.csv"
    summary_json = output_dir / f"{base}_summary.json"

    print(f"Start position: {start}")
    print(f"Max travel from start (mm): {config.max_travel_mm}")
    print(
        f"Step {config.coarse_step_mm} mm, tolerance {config.tolerance_mm} mm, "
        f"{config.attempts_per_position} attempts per position"
    )
    if not args.simulate and not args.yes:
        input(
            "Clear the gantry path, then press Enter to home and start (Ctrl+C to abort): "
        )

    hardware = await OT3Hardware.create(args.mount, args.speed, args.simulate)
    if args.simulate:
        center = Position(
            *[start.get(a) + o for a, o in zip(AXIS_NAMES, SIM_CENTER_OFFSET)]
        )
        scan: ScanFn = SimulatedScanner(
            center, tuple(args.sim_region), args.sim_miss_rate, args.sim_seed  # type: ignore[arg-type]
        ).scan
    else:
        scan = hardware.scan

    logger = ScanLogger(attempts_csv)
    try:
        search = BoundarySearch(
            hardware.move, scan, hardware.read_position, config, start, logger
        )
        results = await search.run()
    except StartPositionError as e:
        raise SystemExit(f"ERROR: {e}") from e
    finally:
        logger.close()

    print_report(results)
    write_summary(
        summary_json,
        results,
        search,
        {k: (str(v) if isinstance(v, Path) else v) for k, v in vars(args).items()},
    )
    print(f"\nAttempt log: {attempts_csv}")
    print(f"Summary:     {summary_json}")


if __name__ == "__main__":
    arg_parser = build_arg_parser()
    asyncio.run(_run(arg_parser.parse_args(), arg_parser))
