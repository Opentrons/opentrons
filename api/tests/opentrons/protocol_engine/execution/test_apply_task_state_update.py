"""When a background task publishes engine state during command execution."""

import asyncio

import pytest

from opentrons_shared_data.deck.types import DeckDefinitionV5
from opentrons_shared_data.robot import load as load_robot

from opentrons.protocol_engine.actions.action_dispatcher import ActionDispatcher
from opentrons.protocol_engine.error_recovery_policy import never_recover
from opentrons.protocol_engine.execution.task_handler import TaskHandler
from opentrons.protocol_engine.resources import ModelUtils
from opentrons.protocol_engine.state import update_types
from opentrons.protocol_engine.state.config import Config
from opentrons.protocol_engine.state.state import StateStore
from opentrons.protocol_engine.types import DeckType, PreconditionTypes
from opentrons.util.change_notifier import ChangeNotifier


def _camera_used_update() -> update_types.StateUpdate:
    state_update = update_types.StateUpdate()
    state_update.precondition_update = update_types.PreconditionUpdate(
        {PreconditionTypes.IS_CAMERA_USED: True}
    )
    return state_update


def _camera_in_use(state_store: StateStore) -> bool:
    return state_store.preconditions.get_precondition().isCameraUsed


@pytest.fixture
def state_store(ot3_standard_deck_def: DeckDefinitionV5) -> StateStore:
    """Get a real state store."""
    return StateStore(
        config=Config(
            robot_type="OT-3 Standard",
            deck_type=DeckType.OT3_STANDARD,
        ),
        deck_definition=ot3_standard_deck_def,
        robot_definition=load_robot("OT-3 Standard"),
        deck_fixed_labware=[],
        change_notifier=ChangeNotifier(),
        is_door_open=False,
        error_recovery_policy=never_recover,
    )


@pytest.fixture
def subject(state_store: StateStore) -> TaskHandler:
    """Get a task handler wired to that store."""
    return TaskHandler(
        state_store=state_store,
        action_dispatcher=ActionDispatcher(state_store),
        model_utils=ModelUtils(),
    )


def test_apply_state_update_is_visible_before_it_returns(
    subject: TaskHandler,
    state_store: StateStore,
) -> None:
    """Stores have the update before apply_state_update returns."""
    assert _camera_in_use(state_store) is False

    subject.apply_state_update(_camera_used_update())

    assert _camera_in_use(state_store) is True


async def test_running_command_sees_update_after_it_awaits(
    subject: TaskHandler,
    state_store: StateStore,
) -> None:
    """A command mid-execute sees a task update after its next await.

    The task runs while the command is waiting. Dispatch applies the stores
    before the command resumes, same as an action from the HTTP API.
    """
    command_is_waiting = asyncio.Event()
    seen_during_execute: list[bool] = []

    async def command_in_execute() -> None:
        seen_during_execute.append(_camera_in_use(state_store))
        command_is_waiting.set()
        await asyncio.sleep(0)
        seen_during_execute.append(_camera_in_use(state_store))

    command_task = asyncio.create_task(command_in_execute())
    await command_is_waiting.wait()

    subject.apply_state_update(_camera_used_update())
    assert _camera_in_use(state_store) is True

    await command_task
    assert seen_during_execute == [False, True]
