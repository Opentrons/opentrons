"""Exercise unattended 96-channel current checks without a live fixture."""

import asyncio
import csv
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from hardware_testing.production_qc.ninety_six_assembly_qc_ot3 import unattended as qc
from hardware_testing.scripts import ninety_six_rail_lifetime_test as script
from opentrons.hardware_control.types import Axis, TipStateType


def _run(root: Path, *options: str) -> Path:
    args = script._parser().parse_args(
        ["--simulate", "--cycles", "1", "--output-dir", str(root), *options]
    )
    with patch("builtins.input", side_effect=AssertionError("interactive prompt")):
        asyncio.run(script._main(args))
    return next(root.iterdir())


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open() as source:
        return list(csv.DictReader(source))


@pytest.mark.parametrize("capacity", ["200", "1000"])
def test_current_follows_park_in_separate_reports(
    tmp_path: Path, capacity: str
) -> None:
    """Run both matrices after the aging files are finalized and never append to them."""
    original = script.run_current_test

    async def inspect(api: Any, path: Path, args: Any) -> None:
        aging = {p: p.read_bytes() for p in path.parent.iterdir() if p.is_file()}
        summary = json.loads(aging[path.parent / "summary.json"])
        assert summary["status"] == "completed" and summary["completed_cycles"] == 1
        assert _rows(path.parent / "samples.csv")[-1]["phase"] == "Park"
        api._backend.move = AsyncMock(wraps=api._backend.move)
        api._backend.home = AsyncMock(wraps=api._backend.home)
        await original(api, path, args)
        assert all(p.read_bytes() == data for p, data in aging.items())
        assert len(api._backend.move.await_args_list) == 18
        for call in api._backend.move.await_args_list:
            assert set(call.args[1]) == {Axis.P_L}
        for call in api._backend.home.await_args_list:
            assert call.args[0] == [Axis.P_L]

    with patch.object(script, "run_current_test", inspect):
        run = _run(tmp_path, "--pipette", capacity)
    current = run / "current_test"
    result = json.loads((current / "current_summary.json").read_text())
    assert result["status"] == "completed" and result["passed_trials"] == 13
    assert result["q_endstop_leds"] == "NOT_VERIFIED"
    assert result["tip_state"] == "ABSENT"
    rows = _rows(current / "current_results.csv")
    assert [
        (r["axis"], float(r["run_current_setpoint_a"]), float(r["speed_mm_s"]))
        for r in rows
    ] == [("P_L", c, s) for c in (0.8, 0.7, 0.6) for s in (5, 15, 22)] + [
        ("Q", c, s) for c in (1.5, 0.7) for s in (8, 12)
    ]
    assert all(r["motion_result"] == "PASS" for r in rows)
    assert all(float(r["return_motor_mm"]) == pytest.approx(0.25) for r in rows[9:])


@pytest.mark.parametrize("failure", ["tip", "encoder", "interrupt", "gear"])
def test_current_failure_keeps_aging_complete(tmp_path: Path, failure: str) -> None:
    """Keep the failed trial, halt and leave the lifetime summary intact."""
    original = script.run_current_test
    halt = AsyncMock()

    async def inject(api: Any, path: Path, args: Any) -> None:
        api.halt = halt
        limits = api.config.motion_settings.default_max_speed
        before = limits[api.gantry_load]
        if failure == "tip":
            api.get_tip_presence_status = AsyncMock(return_value=TipStateType.PRESENT)
        elif failure == "interrupt":
            api._backend.move = AsyncMock(side_effect=asyncio.CancelledError())
        elif failure == "encoder":
            qc.plunger_position = AsyncMock(side_effect=[(0, 0), (73.5, 73.2)])
        else:
            api._backend.tip_action = AsyncMock()
        try:
            await original(api, path, args)
        finally:
            assert limits[api.gantry_load] == before

    error = asyncio.CancelledError if failure == "interrupt" else RuntimeError
    with patch.object(script, "run_current_test", inject), patch.object(
        qc, "plunger_position", qc.plunger_position
    ), pytest.raises(error):
        _run(tmp_path)
    halt.assert_awaited_once()
    run = next(tmp_path.iterdir())
    assert json.loads((run / "summary.json").read_text())["status"] == "completed"
    assert not (run / "fault.json").exists()
    result = json.loads((run / "current_test/current_summary.json").read_text())
    assert result["status"] == ("interrupted" if failure == "interrupt" else "failed")
    rows = _rows(run / "current_test/current_results.csv")
    if failure == "tip":
        assert not rows and result["tip_state"] == "PRESENT"
    else:
        assert len(rows) == (10 if failure == "gear" else 1)
        assert rows[-1]["motion_result"] == "FAIL"
        if failure == "encoder":
            assert rows[-1]["out_encoder_mm"] == "73.2"
            assert rows[-1]["out_motor_mm"] == "73.5"


def test_current_only_and_skip(tmp_path: Path) -> None:
    """Single-purpose modes produce only their own reports."""
    run = _run(tmp_path / "standalone", "--current-test-only")
    assert not (run / "summary.json").exists()
    assert len(_rows(run / "current_test/current_results.csv")) == 13
    run = _run(tmp_path / "skip", "--skip-current-test")
    assert (run / "summary.json").exists() and not (run / "current_test").exists()


def test_aging_failure_never_starts_current(tmp_path: Path) -> None:
    """No QC moves when aging ends early."""
    with patch.object(
        script, "_cycle", side_effect=RuntimeError("aging failed")
    ), pytest.raises(RuntimeError, match="aging failed"):
        _run(tmp_path)
    assert not next(tmp_path.iterdir()).joinpath("current_test").exists()


def test_controller_absolute_q_targets_and_current() -> None:
    """Check the controller path independently of the simulator's incremental moves."""
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from typing import AsyncIterator

    active = []
    targets: list[tuple[float, bool]] = []
    limits = {Axis.to_kind(Axis.Q): 10.0}

    @asynccontextmanager
    async def current(run_currents: Any) -> AsyncIterator[None]:
        active.append(run_currents)
        try:
            yield
        finally:
            active.pop()

    @asynccontextmanager
    async def restore() -> AsyncIterator[None]:
        yield

    async def move(origin: float, moves: Any) -> None:
        assert origin == backend.gear_motor_position
        target, speed = moves[0]
        assert speed == 12
        if active:
            assert active == [{Axis.Q: 0.7}]
            assert limits[Axis.to_kind(Axis.Q)] == speed
        targets.append((target, bool(active)))
        backend.gear_motor_position = target

    backend = SimpleNamespace(
        gear_motor_position=0,
        axis_bounds={Axis.Q: (0, 200)},
        home_tip_motors=AsyncMock(),
        tip_action=move,
        motor_current=current,
        update_constraints_for_gantry_load=lambda load: None,
    )
    api: Any = SimpleNamespace(
        _backend=backend,
        restore_system_constrants=restore,
        gantry_load=SimpleNamespace(value="profile"),
        config=SimpleNamespace(
            motion_settings=SimpleNamespace(
                default_max_speed=SimpleNamespace(profile=limits)
            )
        ),
    )
    asyncio.run(qc._jaws(api, {"speed_mm_s": 12, "run_current_setpoint_a": 0.7}))
    assert targets == [(0.25, False), (29.8, True), (0.25, True)]
    assert backend.home_tip_motors.await_count == 2
    assert not active and limits[Axis.to_kind(Axis.Q)] == 10
