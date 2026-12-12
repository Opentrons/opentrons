"""Check automatic post-burn-in PEEK QC and independent, local CSV reports."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from typing import Any

import pytest

from hardware_testing.opentrons_api import helpers_ot3
from hardware_testing.data.csv_report import CSVReport
from hardware_testing.data.csv_report_io import (
    IncrementalCSVWriter,
    save_report_atomically,
)
from hardware_testing.production_qc import peek_burn_in_qc_ot3 as burn
from hardware_testing.production_qc import peek_current_speed_qc_ot3 as current
from opentrons.hardware_control.types import Axis, OT3Mount


@pytest.mark.parametrize("mount", [OT3Mount.LEFT, OT3Mount.RIGHT])
def test_complete_burn_in_runs_reference_peek_matrix_in_separate_csv(
    mount: OT3Mount, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run the entire chain in simulation and verify real report/motion settings."""
    monkeypatch.setenv("TESTING_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(burn, "TRIALS_PER_CYCLE", 1)
    original_build = helpers_ot3.build_async_ot3_hardware_api
    original_move = current.current_qc._move_plunger
    moves: list[tuple[float, float, float, float]] = []
    captured: dict[str, Any] = {}

    async def build(**kwargs: Any) -> Any:
        api = await original_build(**kwargs)
        api.clean_up = AsyncMock(wraps=api.clean_up)
        captured["api"] = api
        return api

    async def move(
        api: Any,
        mount: Any,
        target: float,
        speed: float,
        amps: float,
        acceleration: float,
    ) -> None:
        moves.append((target, speed, amps, acceleration))
        await original_move(api, mount, target, speed, amps, acceleration)

    with patch.object(helpers_ot3, "build_async_ot3_hardware_api", build), patch.object(
        current.current_qc, "_move_plunger", move
    ), patch.object(burn, "_get_next_pipette_mount", AsyncMock(return_value=[mount])):
        asyncio.run(burn._main(True, 1, 1, True, "1_4", current_trials=1))
    captured["api"].clean_up.assert_awaited_once()
    files = list(tmp_path.rglob("*.csv"))
    assert len(files) == 3
    results = next(p for p in files if p.name.endswith("-results.csv"))
    recorder = next(p for p in files if p.name.endswith("-recorder.csv"))
    post = next(p for p in files if p.name.endswith("-peek-current.csv"))
    assert results.parent == recorder.parent == post.parent
    assert f"_{mount.name.lower()}_progress-1_4" in post.name
    assert "BURN_IN_TEST_RESULTS,PASS" in results.read_text()
    assert "CYCLE-0-CURRENT" in recorder.read_text()
    assert "CYCLE-0-CURRENT" not in post.read_text()
    assert "CURRENT-0.3-AMPS" in post.read_text()
    assert current.SOURCE_REVISION in post.read_text()
    assert "result,PASS" in post.read_text()
    assert len(moves) == 7 * 4 * 2
    assert {m[2] for m in moves} == {0.3, 0.4, 0.45, 0.5, 0.55, 0.75, 1.0}
    assert {m[1] for m in moves} == {50, 70, 80, 90}
    assert {m[3] for m in moves} == {1500}
    assert "0.45" in post.read_text()


@pytest.mark.parametrize("stop_kind", ["current", "cycling", "exception"])
def test_failures_continue_all_blocks_and_post_test(
    stop_kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Current/cycling failures continue; execution faults release the hardware API."""
    monkeypatch.setenv("TESTING_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(burn, "TRIALS_PER_CYCLE", 1)
    original = helpers_ot3.build_async_ot3_hardware_api
    captured: dict[str, Any] = {}

    async def build(**kwargs: Any) -> Any:
        api = await original(**kwargs)
        api.clean_up = AsyncMock(wraps=api.clean_up)
        captured["api"] = api
        return api

    outcome = (
        (0.55, "injected-current-failure", True, True)
        if stop_kind == "current"
        else (0, "", False, False)
    )
    with (
        patch.object(helpers_ot3, "build_async_ot3_hardware_api", build),
        patch.object(burn, "_test_plunger", AsyncMock(return_value=outcome)) as check,
        patch.object(
            burn, "_cycle_plunger", AsyncMock(return_value=(1, "injected-cycle-stall"))
        ) as cycling,
        patch.object(
            burn, "_move_plunger_as_cycle_settings", AsyncMock(return_value="")
        ),
        patch.object(current, "run_after_burn_in", AsyncMock()) as post,
    ):
        if stop_kind == "exception":
            check.side_effect = RuntimeError("injected communication failure")
            with pytest.raises(RuntimeError, match="communication"):
                asyncio.run(burn._main(True, 2, 1, False))
            assert not list(tmp_path.rglob("*-results.csv"))
            assert list(tmp_path.rglob("*-recorder.csv"))
        else:
            asyncio.run(burn._main(True, 2, 1, False))
            assert (
                "BURN_IN_TEST_RESULTS,FAIL"
                in next(tmp_path.rglob("*-results.csv")).read_text()
            )
            assert check.await_count == 3
            assert cycling.await_count == 2
            post.assert_awaited_once()
            content = next(tmp_path.rglob("*-results.csv")).read_text()
            assert "cycle-0,1,FAIL" in content
            assert "cycle-1,1,FAIL" in content
        if stop_kind == "exception":
            post.assert_not_awaited()
    captured["api"].clean_up.assert_awaited_once()


@pytest.mark.parametrize("amps", [0.45, 0.55, 1.0])
@pytest.mark.parametrize("continue_after", [False, True])
def test_burn_all_current_failures_continue(
    continue_after: bool,
    amps: float,
) -> None:
    """Every current/speed/trial/direction is attempted even at failing currents."""

    async def direction(*args: Any, **kwargs: Any) -> bool:
        return args[5] != amps

    with patch.object(burn, "_home_plunger", AsyncMock()), patch.object(
        burn, "_test_direction", AsyncMock(side_effect=direction)
    ) as directions:
        outcome = asyncio.run(
            burn._test_plunger(
                None,
                OT3Mount.LEFT,
                burn._build_recorder_report(1, 2, "continue"),
                0,
                2,
                continue_after,
            )
        )
    assert outcome[0] == amps
    assert outcome[2:] == (True, False)
    assert directions.await_count == 6 * 4 * 2 * 2
    assert f"current-{amps:g}A/speed-60/trial-1/down" in outcome[1]
    assert f"current-{amps:g}A/speed-90/trial-2/up" in outcome[1]


@pytest.mark.parametrize("continue_after", [False, True])
def test_cycling_failure_does_not_skip_remaining_directions_or_trials(
    continue_after: bool,
) -> None:
    """Count failed pairs once and recover before continuing all motions."""
    with patch.object(burn, "_home_plunger", AsyncMock()) as home, patch.object(
        burn,
        "_test_direction_cycle",
        AsyncMock(side_effect=[False, False, True, True, False, True]),
    ) as direction:
        failures, reasons = asyncio.run(
            burn._cycle_plunger(None, OT3Mount.LEFT, 0, 3, continue_after)
        )
    assert failures == 2
    assert direction.await_count == 6
    assert home.await_count == 6
    assert (
        "trial-1/down" in reasons
        and "trial-1/up" in reasons
        and "trial-3/down" in reasons
    )


@pytest.mark.parametrize("hardware_stall", [False, True])
def test_cycling_preparation_records_stalls_and_continues(
    hardware_stall: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Preparation skips alignment checks and homes/continues after a stall."""
    monkeypatch.setenv("TESTING_DATA_DIR", str(tmp_path))

    async def run() -> None:
        api = await helpers_ot3.build_async_ot3_hardware_api(
            is_simulating=True, pipette_left="p1000_multi_v3.4"
        )
        try:
            with (
                patch.object(
                    burn, "_test_plunger", AsyncMock(return_value=(0, "", False, False))
                ),
                patch.object(burn, "_home_plunger", AsyncMock()) as home,
                patch.object(
                    burn,
                    "_record_plunger_alignment_cycle",
                    AsyncMock(return_value=False),
                ) as alignment,
                patch.object(
                    burn,
                    "_move_plunger",
                    AsyncMock(
                        side_effect=burn.StallOrCollisionDetectedError()
                        if hardware_stall
                        else None
                    ),
                ) as move,
                patch.object(
                    burn, "_cycle_plunger", AsyncMock(return_value=(0, ""))
                ) as cycling,
                patch.object(current, "run_after_burn_in", AsyncMock()) as post,
            ):
                await burn._run_mount_burn_in_and_current(
                    api, OT3Mount.LEFT, 1, 1, True, "1_4", 1
                )
                cycling.assert_awaited_once()
                post.assert_awaited_once()
                alignment.assert_not_awaited()
                assert move.await_count == 2
                assert home.await_count == (3 if hardware_stall else 1)
        finally:
            await api.clean_up()

    asyncio.run(run())
    content = next(tmp_path.rglob("*-results.csv")).read_text()
    assert f"BURN_IN_TEST_RESULTS,{'FAIL' if hardware_stall else 'PASS'}" in content
    assert f"cycle-0,0,{'FAIL' if hardware_stall else 'PASS'}" in content
    if hardware_stall:
        assert "preparation/down" in content and "preparation/up" in content


def test_live_recorder_appends_without_full_report_serialization(
    tmp_path: Path,
) -> None:
    """Default-size recorders serialize once on finish, never per sample."""
    report = burn._build_recorder_report(50, 10, "performance")
    path = tmp_path / "recorder.csv"
    writer = IncrementalCSVWriter(report, path)
    api = SimpleNamespace(
        is_simulator=True, current_position_ot3=AsyncMock(return_value={Axis.P_L: 0})
    )
    original_str = CSVReport.__str__
    with patch.object(
        CSVReport, "__str__", autospec=True, side_effect=original_str
    ) as serialize:

        async def record() -> None:
            for trial in range(10):
                for direction in ("down", "up"):
                    for pos in ("start", "end"):
                        await burn._record_plunger_alignment(
                            api,
                            OT3Mount.LEFT,
                            report,
                            0,
                            trial,
                            0.4,
                            60,
                            direction,
                            pos,
                            on_recorded=writer,
                        )

        asyncio.run(record())
        serialize.assert_not_called()
        live = path.read_text()
        assert len(live.encode()) < 100_000
        assert "trial-9-up-end,0.4,60.0,0.0,0.0,True,PASS" in live
        writer.finish()
        assert serialize.call_count == 1
    assert "RESULT_CYCLE-0-CURRENT-0.4-AMPS,PASS" in path.read_text()


@pytest.mark.parametrize("failure", ["serialization", "fsync", "replace"])
def test_atomic_snapshot_keeps_previous_report_on_write_failure(
    failure: str, tmp_path: Path
) -> None:
    """A failed snapshot never truncates the last readable report or leaves temp files."""
    path = tmp_path / "results.csv"
    path.write_text("previous complete report\n")
    target = {
        "serialization": "hardware_testing.data.csv_report.CSVReport.__str__",
        "fsync": "hardware_testing.data.csv_report_io.os.fsync",
        "replace": "hardware_testing.data.csv_report_io.os.replace",
    }[failure]
    with patch(target, side_effect=OSError("disk error")), pytest.raises(OSError):
        save_report_atomically(burn._build_results_report(1, 1, "atomic"), path)
    assert path.read_text() == "previous complete report\n"
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize(
    "failure_current,continue_after,expected_result",
    [
        (0.3, True, "PASS"),
        (0.45, True, "FAIL"),
        (0.3, False, "PASS"),
        (1.0, False, "FAIL"),
    ],
)
def test_peek_failure_threshold_and_unconditional_continuation(
    failure_current: float, continue_after: bool, expected_result: str, tmp_path: Path
) -> None:
    """Both legacy flag values scan every direction and preserve threshold verdicts."""

    async def run() -> None:
        api = await helpers_ot3.build_async_ot3_hardware_api(
            is_simulating=True, pipette_right="p1000_multi_v3.4"
        )
        sn = helpers_ot3._get_serial_for_dut(
            api, helpers_ot3.DeviceUnderTest.PIPETTE_RIGHT
        )

        async def direction(*args: Any) -> bool:
            assert args[1] == OT3Mount.RIGHT
            return args[4] != failure_current

        try:
            with patch.object(
                current, "_direction", AsyncMock(side_effect=direction)
            ) as directions, patch.object(
                current.current_qc, "_home_plunger", AsyncMock()
            ):
                await current.run_after_burn_in(
                    api,
                    OT3Mount.RIGHT,
                    tmp_path / "current.csv",
                    "run-test",
                    sn,
                    "1_4",
                    1,
                    continue_after,
                )
                assert directions.await_count == 7 * 4 * 2
        finally:
            await api.clean_up()

    asyncio.run(run())
    content = (tmp_path / "current.csv").read_text()
    assert f"result,{expected_result}" in content
    assert "completed_matrix,True" in content
    assert f"{failure_current}A/50.0mm_s/trial-1/down" in content


def test_peek_report_requires_results_at_point_45_and_above() -> None:
    """All start/end records at required currents include pass/fail cells."""
    report = current._build_report(5, "reference", 0.45)
    for amps in current.PEEK_CURRENTS:
        section = report[current.current_qc._get_section_tag(amps)]
        assert len(section.lines) == 4 * 5 * 2 * 2
        assert all(
            line.num_data_points == (5 if amps >= 0.45 else 4) for line in section.lines
        )
    assert current.STALL_THRESHOLD_MM == 0.1


@pytest.mark.parametrize("cancelled", [False, True])
def test_post_current_error_preserves_three_csvs_and_releases_api(
    cancelled: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Post-test faults/cancellation must retain burn-in results and partial current data."""
    monkeypatch.setenv("TESTING_DATA_DIR", str(tmp_path))
    original = helpers_ot3.build_async_ot3_hardware_api
    captured: dict[str, Any] = {}

    async def build(**kwargs: Any) -> Any:
        api = await original(**kwargs)
        api.clean_up = AsyncMock(wraps=api.clean_up)
        captured["api"] = api
        return api

    exc = (
        asyncio.CancelledError("cancelled")
        if cancelled
        else RuntimeError("current communication failure")
    )
    with (
        patch.object(helpers_ot3, "build_async_ot3_hardware_api", build),
        patch.object(
            burn, "_test_plunger", AsyncMock(return_value=(0, "", False, False))
        ),
        patch.object(burn, "_cycle_plunger", AsyncMock(return_value=(0, ""))),
        patch.object(
            burn, "_move_plunger_as_cycle_settings", AsyncMock(return_value="")
        ),
        patch.object(current, "_direction", AsyncMock(side_effect=exc)),
        pytest.raises(type(exc)),
    ):
        asyncio.run(burn._main(True, 1, 1, True))
    assert len(list(tmp_path.rglob("*.csv"))) == 3
    assert (
        "BURN_IN_TEST_RESULTS,PASS" in next(tmp_path.rglob("*-results.csv")).read_text()
    )
    post = next(tmp_path.rglob("*-peek-current.csv")).read_text()
    assert type(exc).__name__ in post and "result,FAIL" in post
    captured["api"].clean_up.assert_awaited_once()


@pytest.mark.parametrize("start_cycle", [0, 500, 11815, 64999])
def test_resume_runs_exact_remaining_attempts(start_cycle: int) -> None:
    """Partial first blocks preserve original indices and never repeat prior pairs."""
    from unittest.mock import Mock

    results = Mock()
    with (
        patch.object(
            burn, "_test_plunger", AsyncMock(return_value=(0, "", False, False))
        ) as checks,
        patch.object(
            burn, "_move_plunger_as_cycle_settings", AsyncMock(return_value="")
        ),
        patch.object(
            burn, "_cycle_plunger", AsyncMock(return_value=(0, ""))
        ) as cycling,
    ):
        asyncio.run(
            burn._run_burn_in(
                None,
                OT3Mount.LEFT,
                130,
                1,
                True,
                None,
                None,
                results,
                start_cycle=start_cycle,
            )
        )
    assert sum(call.args[3] for call in cycling.await_args_list) == 65000 - start_cycle
    first = cycling.await_args_list[0]
    assert first.args[2] == start_cycle // 500 * 500
    assert first.args[3] == 500 - start_cycle % 500
    assert first.kwargs["trial_offset"] == start_cycle % 500
    assert checks.await_args.args[3] == 65000
    assert checks.await_count == cycling.await_count + 1


@pytest.mark.parametrize("start_cycle", [-1, 65000, 65001])
def test_invalid_resume_offset_rejected_before_hardware_start(start_cycle: int) -> None:
    """Bad offsets must not connect to or move a device."""
    with patch.object(
        helpers_ot3, "build_async_ot3_hardware_api", AsyncMock()
    ) as build:
        with pytest.raises(ValueError, match="Start cycle"):
            asyncio.run(burn._main(True, 130, 1, True, start_cycle=start_cycle))
        build.assert_not_awaited()
