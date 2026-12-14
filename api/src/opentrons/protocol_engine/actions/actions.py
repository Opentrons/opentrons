"""State store actions.

Actions can be passed to the ActionDispatcher, where they will trigger
reactions in objects that subscribe to the pipeline, like the StateStore.
"""

import dataclasses
from datetime import datetime
from typing import Dict, List, Optional, Tuple, Union

from opentrons_shared_data.errors import EnumeratedError
from opentrons_shared_data.labware.labware_definition import LabwareDefinition
from opentrons_shared_data.util import StrEnum

from ..commands import (
    Command,
    CommandCreate,
    CommandDefinedErrorData,
)
from ..error_recovery_policy import ErrorRecoveryPolicy, ErrorRecoveryType
from ..errors import ErrorOccurrence
from ..notes.notes import CommandNote
from ..resources.camera_provider import CameraSettings
from ..state.update_types import StateUpdate
from ..types import (
    DeckConfigurationType,
    LabwareOffsetCreateInternal,
    Liquid,
    ModuleDefinition,
    PeripheralDefinition,
    Task,
)
from opentrons.hardware_control.modules import LiveData
from opentrons.hardware_control.types import DoorState


@dataclasses.dataclass(frozen=True)
class PlayAction:
    """Start or resume processing commands in the engine."""

    requested_at: datetime


class PauseSource(StrEnum):
    """The source of a PauseAction.

    Attributes:
        CLIENT: the pause came externally, from the engine client.
        PROTOCOL: the pause came from the protocol itself.
    """

    CLIENT = "client"
    PROTOCOL = "protocol"


@dataclasses.dataclass(frozen=True)
class PauseAction:
    """Pause processing commands in the engine."""

    source: PauseSource


@dataclasses.dataclass(frozen=True)
class StopAction:
    """Request engine execution to stop soon."""

    from_asynchronous_error: bool = False


@dataclasses.dataclass(frozen=True)
class ResumeFromRecoveryAction:
    """See `ProtocolEngine.resume_from_recovery()`."""

    state_update: StateUpdate


@dataclasses.dataclass(frozen=True)
class MarkProtocolPauseDeferredAction:
    """Record that error recovery interrupted an in-flight protocol pause."""


@dataclasses.dataclass(frozen=True)
class FinishErrorDetails:
    """Error details for the payload of a FinishAction or HardwareStoppedAction."""

    error: Exception
    error_id: str
    created_at: datetime


@dataclasses.dataclass(frozen=True)
class FinishAction:
    """Gracefully stop processing commands in the engine."""

    set_run_status: bool = True
    """Whether to set the engine status depending on `error_details`.

    If True, the engine status will be marked `succeeded` or `failed`, depending on `error_details`.
    If False, the engine status will be marked `stopped`.
    """

    error_details: Optional[FinishErrorDetails] = None
    """The fatal error that caused the run to fail."""


@dataclasses.dataclass(frozen=True)
class HardwareStoppedAction:
    """An action dispatched after hardware has been stopped for good, for this engine instance."""

    completed_at: datetime

    finish_error_details: Optional[FinishErrorDetails]
    """The error that happened while doing post-run finish steps (homing and dropping tips)."""


@dataclasses.dataclass(frozen=True)
class DoorChangeAction:
    """Handle events coming in from hardware control."""

    door_state: DoorState
    module_serial: str | None = None


@dataclasses.dataclass(frozen=True)
class QueueCommandAction:
    """Add a command request to the queue."""

    command_id: str
    created_at: datetime
    request: CommandCreate
    request_hash: Optional[str]
    failed_command_id: Optional[str] = None


@dataclasses.dataclass(frozen=True)
class RunCommandAction:
    """Mark a given command as running.

    At the time of dispatching this action, the command must be queued,
    and no other command may be running.
    """

    command_id: str
    started_at: datetime


@dataclasses.dataclass(frozen=True)
class SucceedCommandAction:
    """Mark a given command as succeeded.

    At the time of dispatching this action, the command must be running.
    """

    command: Command
    """The command in its new succeeded state."""

    state_update: StateUpdate = dataclasses.field(
        # todo(mm, 2024-08-26): This has a default only to make it easier to transition
        # old tests while https://opentrons.atlassian.net/browse/EXEC-639 is in
        # progress. Make this mandatory when that's completed.
        default_factory=StateUpdate
    )


@dataclasses.dataclass(frozen=True)
class BeginAwaitingRecoveryAction:
    """Enter error recovery without marking the associated command as failed.

    Used when a background task or async module error occurs after a ``start_*``
    command has already succeeded.
    """

    command_id: str
    """The command to recover from."""

    error_id: str
    """An ID to assign to the recovery error.

    Must be unique to this occurrence of the error.
    """

    failed_at: datetime
    """When the error occurred."""

    error: Union[CommandDefinedErrorData, EnumeratedError]
    """The error that triggered recovery."""

    notes: List[CommandNote]
    """Debug notes to associate with the recovery error."""

    type: ErrorRecoveryType
    """How this error should be handled in the context of the overall run."""

    command: Command
    """The associated command in its current state."""


@dataclasses.dataclass(frozen=True)
class FailCommandAction:
    """Mark a given command as failed.

    Normally dispatched while the command is running.
    """

    command_id: str
    """The command to fail."""

    error_id: str
    """An ID to assign to the command's error.

    Must be unique to this occurrence of the error.

    todo(mm, 2024-05-13): This is redundant with `error` when it's a defined error.
    """

    failed_at: datetime
    """When the command failed.

    todo(mm, 2024-05-13): This is redundant with `error` when it's a defined error.
    """

    error: Union[CommandDefinedErrorData, EnumeratedError]
    """The error that caused the command to fail.

    If it was a defined error, this should be the `DefinedErrorData` that the command
    returned.

    If it was an undefined error, this should be the underlying exception
    that caused the command to fail, represented as an `EnumeratedError`.
    """

    notes: List[CommandNote]
    """Overwrite the command's `.notes` with these."""

    type: ErrorRecoveryType
    """How this error should be handled in the context of the overall run."""

    # This is a quick hack so FailCommandAction handlers can get the params of the
    # command that failed. We probably want this to be a new "failure details"
    # object instead, similar to how succeeded commands can send a "private result"
    # to Protocol Engine internals.
    running_command: Command
    """The command to fail, in its prior `running` state."""


@dataclasses.dataclass(frozen=True)
class StartTaskAction:
    """Store new task in state."""

    task: Task
    originating_command_id: str | None = None


@dataclasses.dataclass(frozen=True)
class FinishTaskAction:
    """Mark task as finished in state."""

    task_id: str
    finished_at: datetime
    error: ErrorOccurrence | None


@dataclasses.dataclass(frozen=True)
class ApplyTaskStateUpdateAction:
    """Apply engine state produced while a background task is running.

    A ``start_*`` command returns before its task finishes, so the state update
    on ``SucceedCommandAction`` is the state at task start. The task dispatches
    this action when it later reaches a state the rest of the engine must see.

    Dispatch is synchronous. The stores apply ``state_update`` before
    ``ActionDispatcher.dispatch`` returns. The task shares the command loop, so
    this can run while another command is waiting inside ``execute``. That
    command sees the new state on its next read. An action dispatched from the
    HTTP API lands the same way.

    This is not ordered with ``FinishTaskAction``. That action is posted from
    the task's done callback and can run after the next command has started.
    """

    state_update: StateUpdate


@dataclasses.dataclass(frozen=True)
class AddLabwareOffsetAction:
    """Add a labware offset, to apply to subsequent `LoadLabwareCommand`s."""

    labware_offset_id: str
    created_at: datetime
    request: LabwareOffsetCreateInternal


@dataclasses.dataclass(frozen=True)
class AddLabwareDefinitionAction:
    """Add a labware definition, to apply to subsequent `LoadLabwareCommand`s."""

    definition: LabwareDefinition


@dataclasses.dataclass(frozen=True)
class AddCameraSettingsAction:
    """Add Camera settings to be used in place of the Camera Provider accessible settings."""

    enablement_settings: CameraSettings


@dataclasses.dataclass(frozen=True)
class AddCameraCaptureImageSettingsAction:
    """Add Camera capture image settings to be used in place of the system default settings."""

    camera_id: Optional[str] = None
    resolution: Optional[Tuple[int, int]] = None
    zoom: Optional[float] = None
    pan: Optional[Tuple[int, int]] = None
    contrast: Optional[float] = None
    brightness: Optional[float] = None
    saturation: Optional[float] = None


@dataclasses.dataclass(frozen=True)
class AddLiquidAction:
    """Add a liquid, to apply to subsequent `LoadLiquid`s."""

    liquid: Liquid


@dataclasses.dataclass(frozen=True)
class SetDeckConfigurationAction:
    """See `ProtocolEngine.set_deck_configuration()`."""

    deck_configuration: Optional[DeckConfigurationType]


@dataclasses.dataclass(frozen=True)
class AddAddressableAreaAction:
    """Add a single addressable area to state.

    This differs from the deck configuration in SetDeckConfigurationAction which
    sends over a mapping of cutout fixtures. This action will only load one addressable
    area and that should be pre-validated before being sent via the action.
    """

    addressable_area_name: str


@dataclasses.dataclass(frozen=True)
class AddModuleAction:
    """Add an attached module directly to state without a location."""

    module_id: str
    serial_number: str
    definition: ModuleDefinition
    module_live_data: LiveData


@dataclasses.dataclass(frozen=True)
class AddPeripheralAction:
    """Add an attached peripheral directly to state without a location."""

    peripheral_id: str
    serial_number: str
    definition: PeripheralDefinition


@dataclasses.dataclass(frozen=True)
class SetPipetteMovementSpeedAction:
    """Set the speed of a pipette's X/Y/Z movements. Does not affect plunger speed.

    None will use the hardware API's default.
    """

    pipette_id: str
    speed: Optional[float]


@dataclasses.dataclass(frozen=True)
class SetErrorRecoveryPolicyAction:
    """See `ProtocolEngine.set_error_recovery_policy()`."""

    error_recovery_policy: ErrorRecoveryPolicy


@dataclasses.dataclass(frozen=True)
class CreateUserCommandAnnotation:
    """Creates a user command annotation."""

    annotation_id: str
    name: str
    description: Optional[str]
    params: Dict[str, Union[str, float, int]]


Action = Union[
    PlayAction,
    PauseAction,
    MarkProtocolPauseDeferredAction,
    StopAction,
    ResumeFromRecoveryAction,
    FinishAction,
    HardwareStoppedAction,
    DoorChangeAction,
    QueueCommandAction,
    RunCommandAction,
    SucceedCommandAction,
    BeginAwaitingRecoveryAction,
    FailCommandAction,
    AddLabwareOffsetAction,
    AddLabwareDefinitionAction,
    AddModuleAction,
    AddCameraSettingsAction,
    AddCameraCaptureImageSettingsAction,
    SetDeckConfigurationAction,
    AddAddressableAreaAction,
    AddLiquidAction,
    SetPipetteMovementSpeedAction,
    SetErrorRecoveryPolicyAction,
    CreateUserCommandAnnotation,
    StartTaskAction,
    FinishTaskAction,
    ApplyTaskStateUpdateAction,
]
