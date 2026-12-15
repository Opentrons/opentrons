"""Verify bounded PEEK homing recovery and persistent waiting without motion."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from hardware_testing.production_qc import peek_recovery as recovery
from opentrons.hardware_control.types import EstopState, OT3Mount
from opentrons_shared_data.errors.exceptions import (
    MoveConditionNotMetError,
    StallOrCollisionDetectedError,
)


def _api() -> SimpleNamespace:
    return SimpleNamespace(
        get_estop_state=lambda: EstopState.DISENGAGED, halt=AsyncMock()
    )


@pytest.mark.parametrize(
    "error_type", [StallOrCollisionDetectedError, MoveConditionNotMetError]
)
@pytest.mark.parametrize(
    "mount,node", [(OT3Mount.LEFT, "pipette_left"), (OT3Mount.RIGHT, "pipette_right")]
)
def test_transient_homing_failure_recovers_without_leaving_run(
    error_type: type[Exception], mount: OT3Mount, node: str, tmp_path: Path
) -> None:
    """Both errors from either pipette retain evidence and retry after a halt."""
    controller = recovery.HomingRecovery(tmp_path)
    api = _api()
    action = AsyncMock(side_effect=[error_type(detail={"node": node}), None])
    with patch.object(recovery.asyncio, "sleep", AsyncMock()) as sleep:
        asyncio.run(controller.home(api, mount, action))
    assert action.await_count == 2
    api.halt.assert_awaited_once()
    sleep.assert_awaited_once_with(5)
    assert controller.failures == 1
    assert (
        json.loads((tmp_path / "recovery_status.json").read_text())["status"]
        == "running"
    )
    events = [
        json.loads(line)["kind"]
        for line in (tmp_path / "recovery_events.jsonl").read_text().splitlines()
    ]
    assert events == ["home_failed", "home_recovered"]


def test_persistent_fault_waits_after_three_retries_and_resumes(tmp_path: Path) -> None:
    """No fifth homing motion occurs until operator resume is received."""
    controller = recovery.HomingRecovery(tmp_path)
    api = _api()
    error = StallOrCollisionDetectedError(detail={"node": "pipette_left"})
    action = AsyncMock(side_effect=[error] * 4 + [None])

    async def pause(reason: str) -> None:
        assert action.await_count == 4
        assert api.halt.await_count == 4

    with patch.object(recovery.asyncio, "sleep", AsyncMock()) as sleep, patch.object(
        controller, "pause", AsyncMock(side_effect=pause)
    ) as paused:
        asyncio.run(controller.home(api, OT3Mount.LEFT, action))
    assert sleep.await_count == 3
    paused.assert_awaited_once()
    assert action.await_count == 5


def test_pause_rejects_stale_resume_and_leaves_progress_untouched(
    tmp_path: Path,
) -> None:
    """A matching readiness confirmation is required to leave the wait loop."""
    controller = recovery.HomingRecovery(tmp_path)
    calls = 0

    async def sleep(seconds: float) -> None:
        nonlocal calls
        calls += 1
        status = json.loads((tmp_path / "recovery_status.json").read_text())
        request = {
            "action": "resume",
            "fixture_ready": True,
            "fault_id": "old" if calls == 1 else status["fault_id"],
        }
        (tmp_path / "recovery_control.json").write_text(json.dumps(request))

    with patch.object(recovery.asyncio, "sleep", sleep):
        asyncio.run(controller.pause("inspect fixture"))
    assert calls == 2
    assert (
        json.loads((tmp_path / "recovery_status.json").read_text())["status"]
        == "recovering"
    )


@pytest.mark.parametrize(
    "error",
    [
        StallOrCollisionDetectedError(detail={"node": "head_l"}),
        StallOrCollisionDetectedError(),
        RuntimeError("CAN offline"),
        asyncio.CancelledError(),
    ],
)
def test_unrelated_faults_and_cancellation_are_never_retried(
    error: BaseException, tmp_path: Path
) -> None:
    """Recovery must not absorb Z faults, unknown failures or user cancellation."""
    controller = recovery.HomingRecovery(tmp_path)
    action = AsyncMock(side_effect=error)
    api = _api()
    with pytest.raises(type(error)):
        asyncio.run(controller.home(api, OT3Mount.LEFT, action))
    action.assert_awaited_once()
    api.halt.assert_not_awaited()


def test_estop_prevents_homing_until_operator_has_cleared_it(tmp_path: Path) -> None:
    """Do not clear emergency stop automatically or move while it is engaged."""
    controller = recovery.HomingRecovery(tmp_path)
    state = EstopState.PHYSICALLY_ENGAGED
    api = _api()
    api.get_estop_state = lambda: state
    action = AsyncMock()

    async def pause(reason: str) -> None:
        nonlocal state
        action.assert_not_awaited()
        state = EstopState.DISENGAGED

    with patch.object(controller, "pause", AsyncMock(side_effect=pause)) as paused:
        asyncio.run(controller.home(api, OT3Mount.LEFT, action))
    paused.assert_awaited_once()
    action.assert_awaited_once()


def test_failed_halt_must_succeed_before_next_home(tmp_path: Path) -> None:
    """Operator resume alone cannot override a failed motor stop."""
    controller = recovery.HomingRecovery(tmp_path)
    api = _api()
    api.halt.side_effect = [RuntimeError("stop failed"), None]
    action = AsyncMock(
        side_effect=[
            StallOrCollisionDetectedError(detail={"node": "pipette_left"}),
            None,
        ]
    )
    with patch.object(controller, "pause", AsyncMock()) as pause, patch.object(
        recovery.asyncio, "sleep", AsyncMock()
    ):
        asyncio.run(controller.home(api, OT3Mount.LEFT, action))
    pause.assert_awaited_once()
    assert api.halt.await_count == 2
    assert action.await_count == 2


@pytest.mark.parametrize("phase", ["burn", "current"])
def test_both_test_stages_use_recovery_and_preserve_failed_verdict(
    phase: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A recovered error cannot turn into PASS or prevent the next test stage."""
    from hardware_testing.opentrons_api import helpers_ot3
    from hardware_testing.production_qc import peek_burn_in_qc_ot3 as burn
    from hardware_testing.production_qc import peek_current_speed_qc_ot3 as current

    monkeypatch.setenv("TESTING_DATA_DIR", str(tmp_path))

    async def run() -> None:
        api = await helpers_ot3.build_async_ot3_hardware_api(
            is_simulating=True, pipette_left="p1000_multi_v3.4"
        )
        fault = StallOrCollisionDetectedError(detail={"node": "pipette_left"})

        async def burn_stage(*args: object, **kwargs: object) -> tuple:
            if phase == "burn":
                await burn._home_plunger(api, OT3Mount.LEFT)
            return True, True, [], []

        async def matrix(*args: object, **kwargs: object) -> bool:
            if phase == "current":
                await current._home_plunger(api, OT3Mount.LEFT)
            return True

        target = burn if phase == "burn" else current.current_qc
        name = "_home_plunger_once" if phase == "burn" else "_home_plunger"
        try:
            with (
                patch.object(target, name, AsyncMock(side_effect=[fault, None])),
                patch.object(recovery.asyncio, "sleep", AsyncMock()),
                patch.object(burn, "_run_burn_in", burn_stage),
                patch.object(current, "_matrix", AsyncMock(side_effect=matrix)) as post,
            ):
                await burn._run_mount_burn_in_and_current(
                    api, OT3Mount.LEFT, 1, 1, True, "1_4", 1
                )
                post.assert_awaited_once()
        finally:
            await api.clean_up()

    asyncio.run(run())
    burn_csv = next(tmp_path.rglob("*-results.csv")).read_text()
    post_csv = next(tmp_path.rglob("*-peek-current.csv")).read_text()
    assert f"BURN_IN_TEST_RESULTS,{'FAIL' if phase == 'burn' else 'PASS'}" in burn_csv
    assert f"result,{'FAIL' if phase == 'current' else 'PASS'}" in post_csv
    assert "home_failed" in next(tmp_path.rglob("recovery_events.jsonl")).read_text()


def test_full_home_fallback_restores_before_original_home_completes(
    tmp_path: Path,
) -> None:
    """Full home runs once after three retries, before completing the original request."""
    order = []
    fault = StallOrCollisionDetectedError(detail={"node": "pipette_left"})
    attempts = 0

    async def original_home() -> None:
        nonlocal attempts
        attempts += 1
        order.append("plunger-home")
        if attempts <= 4:
            raise fault

    async def fallback() -> None:
        assert attempts == 4
        order.extend(["full-home", "restore-position"])

    api = _api()
    full_home = AsyncMock(side_effect=fallback)
    controller = recovery.HomingRecovery(tmp_path, full_home=full_home)
    with patch.object(recovery.asyncio, "sleep", AsyncMock()) as sleep, patch.object(
        controller, "pause", AsyncMock()
    ) as pause:
        asyncio.run(controller.home(api, OT3Mount.LEFT, original_home))
    full_home.assert_awaited_once()
    pause.assert_not_awaited()
    assert sleep.await_count == 3
    assert order == ["plunger-home"] * 4 + [
        "full-home",
        "restore-position",
        "plunger-home",
    ]
    assert controller.failures == 4


@pytest.mark.parametrize(
    "failure_stage", ["full_home", "restore_position", "plunger_after_restore"]
)
def test_failed_full_home_is_not_repeated_without_operator_resume(
    failure_stage: str, tmp_path: Path
) -> None:
    """Failed fallback or another plunger failure pauses instead of running more full homes."""
    full_fault = StallOrCollisionDetectedError(detail={"node": "head_l"})
    plunger_fault = StallOrCollisionDetectedError(detail={"node": "pipette_left"})
    action = AsyncMock(side_effect=plunger_fault)

    async def fallback() -> None:
        if failure_stage != "plunger_after_restore":
            raise full_fault if failure_stage == "full_home" else RuntimeError(
                "restore failed"
            )

    full_home = AsyncMock(side_effect=fallback)
    api = _api()
    controller = recovery.HomingRecovery(tmp_path, full_home=full_home)
    with patch.object(recovery.asyncio, "sleep", AsyncMock()), patch.object(
        controller, "pause", AsyncMock(side_effect=asyncio.CancelledError())
    ) as pause:
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(controller.home(api, OT3Mount.LEFT, action))
    full_home.assert_awaited_once()
    pause.assert_awaited_once()
    assert action.await_count == (5 if failure_stage == "plunger_after_restore" else 4)
    if failure_stage == "restore_position":
        assert "restore failed" in pause.await_args.args[0]


def test_full_home_restores_xy_at_home_height_before_each_z() -> None:
    """The return path preserves the captured mount coordinates with no diagonal descent."""
    from opentrons.types import Point
    from opentrons.hardware_control.types import CriticalPoint

    left = Point(100, 200, 150)
    right = Point(140, 200, 160)
    home = Point(0, 0, 300)
    api = SimpleNamespace(
        axis_is_present=lambda axis: True,
        gantry_position=AsyncMock(side_effect=[left, right, home]),
        home=AsyncMock(),
        move_to=AsyncMock(),
    )

    async def run() -> None:
        fallback = await recovery.capture_test_position(api)
        api.home.assert_not_awaited()
        api.move_to.assert_not_awaited()
        await fallback()

    asyncio.run(run())
    api.home.assert_awaited_once_with()
    moves = api.move_to.await_args_list
    assert len(moves) == 3
    assert moves[0].args == (OT3Mount.LEFT, Point(100, 200, 300))
    assert moves[1].args == (OT3Mount.LEFT, left)
    assert moves[2].args == (OT3Mount.RIGHT, right)
    assert all(call.kwargs == {"critical_point": CriticalPoint.MOUNT} for call in moves)


def test_estop_during_plunger_retries_prevents_full_home(tmp_path: Path) -> None:
    """A newly engaged estop cannot be cleared by fallback homing."""
    api = _api()
    states = iter([EstopState.DISENGAGED] * 4 + [EstopState.PHYSICALLY_ENGAGED])
    api.get_estop_state = lambda: next(states)
    full_home = AsyncMock()
    controller = recovery.HomingRecovery(tmp_path, full_home=full_home)
    action = AsyncMock(
        side_effect=StallOrCollisionDetectedError(detail={"node": "pipette_left"})
    )
    with patch.object(recovery.asyncio, "sleep", AsyncMock()), patch.object(
        controller, "pause", AsyncMock(side_effect=asyncio.CancelledError())
    ):
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(controller.home(api, OT3Mount.LEFT, action))
    full_home.assert_not_awaited()
