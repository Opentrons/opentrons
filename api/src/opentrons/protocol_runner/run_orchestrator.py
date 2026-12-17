"""Engine/Runner provider."""

from __future__ import annotations

from typing import Any, AsyncGenerator, Dict, List, Mapping, Optional, Tuple, Union

from anyio import move_on_after

from opentrons_shared_data.errors import EnumeratedError
from opentrons_shared_data.labware.labware_definition import LabwareDefinition
from opentrons_shared_data.labware.types import LabwareUri
from opentrons_shared_data.robot.types import RobotType

from ..hardware_control import HardwareControlAPI
from ..hardware_control.modules import (
    AbstractModule as HardwareModuleAPI,
)
from ..hardware_control.modules import (
    ModuleModel as HardwareModuleModel,
)
from ..protocol_engine import (
    Command,
    CommandCreate,
    CommandErrorSlice,
    CommandPointer,
    DeckType,
    ErrorOccurrence,
    JsonCommandSlice,
    ProtocolEngine,
    StateSummary,
)
from ..protocol_engine.error_recovery_policy import ErrorRecoveryPolicy
from ..protocol_engine.errors import RunStoppedError
from ..protocol_engine.resources.camera_provider import CameraProvider, CameraSettings
from ..protocol_engine.state.module_substates import FlexStackerSubState
from ..protocol_engine.types import (
    CommandPreconditions,
    CSVRuntimeParamPaths,
    DeckConfigurationType,
    EngineStatus,
    LabwareOffset,
    LabwareOffsetCreate,
    LegacyLabwareOffsetCreate,
    ModuleModel,
    PostRunHardwareState,
    PrimitiveRunTimeParamValuesType,
    RunTimeParameter,
)
from ..protocol_reader import JsonProtocolConfig, ProtocolSource, PythonProtocolConfig
from ..protocols.parse import PythonParseMode
from . import EngineRunResult, JsonRunner, PythonAndLegacyRunner, protocol_runner
from .run_coordinator import (
    AbstractRunCoordinator,
    ParseMode,
    RunNotFound,
    UnknownProtocolParseMode,
)
from opentrons.protocol_engine.state.commands import CommandAnnotationsSlice
from opentrons.protocol_engine.types import CommandAnnotation
from opentrons.types import NozzleMapInterface


class RunOrchestrator(AbstractRunCoordinator):
    """Provider for runners and associated protocol engine.

    Build runners, manage command execution, run state and in-memory protocol engine associated to the runners.
    """

    _protocol_runner: Optional[
        Union[protocol_runner.JsonRunner, protocol_runner.PythonAndLegacyRunner, None]
    ]
    _setup_runner: protocol_runner.LiveRunner
    _fixit_runner: protocol_runner.LiveRunner
    _protocol_live_runner: protocol_runner.LiveRunner
    _hardware_api: HardwareControlAPI
    _protocol_engine: ProtocolEngine
    _camera_provider: Optional[CameraProvider] = None

    def __init__(
        self,
        protocol_engine: ProtocolEngine,
        hardware_api: HardwareControlAPI,
        fixit_runner: protocol_runner.LiveRunner,
        setup_runner: protocol_runner.LiveRunner,
        protocol_live_runner: protocol_runner.LiveRunner,
        camera_provider: Optional[CameraProvider] = None,
        json_or_python_protocol_runner: Optional[
            Union[protocol_runner.PythonAndLegacyRunner, protocol_runner.JsonRunner]
        ] = None,
        run_id: Optional[str] = None,
    ) -> None:
        """Initialize a run orchestrator interface.

        Arguments:
            protocol_engine: Protocol engine instance.
            hardware_api: Hardware control API instance.
            fixit_runner: LiveRunner for fixit commands.
            setup_runner: LiveRunner for setup commands.
            protocol_live_runner: LiveRunner for protocol commands.
            json_or_python_protocol_runner: JsonRunner/PythonAndLegacyRunner for protocol commands.
            camera_provider: Provides callbacks to Camera interface.
            run_id: run id if any, associated to the runner/engine.
        """
        self._run_id = run_id
        self._protocol_engine = protocol_engine
        self._protocol_runner = json_or_python_protocol_runner
        self._setup_runner = setup_runner
        self._fixit_runner = fixit_runner
        self._protocol_live_runner = protocol_live_runner
        self._camera_provider = camera_provider
        self._fixit_runner.prepare()
        self._setup_runner.prepare()
        self._protocol_engine.set_and_start_queue_worker(self.command_generator)
        # used by SimulatingRunOrchestrator to clean up the simulating hardware controller
        self._hardware_api = hardware_api
        self._commands_deleted = False

    @property
    def run_id(self) -> str:
        """Get the "current" persisted run_id."""
        if not self._run_id:
            raise RunNotFound()
        return self._run_id

    @classmethod
    def build_orchestrator(
        cls,
        hardware_api: HardwareControlAPI,
        protocol_engine: ProtocolEngine,
        camera_provider: Optional[CameraProvider] = None,
        protocol_config: Optional[
            Union[JsonProtocolConfig, PythonProtocolConfig]
        ] = None,
        post_run_hardware_state: PostRunHardwareState = PostRunHardwareState.HOME_AND_STAY_ENGAGED,
        drop_tips_after_run: bool = True,
        run_id: Optional[str] = None,
    ) -> "RunOrchestrator":
        """Build a RunOrchestrator provider."""
        setup_runner = protocol_runner.LiveRunner(
            protocol_engine=protocol_engine,
            hardware_api=hardware_api,
        )
        fixit_runner = protocol_runner.LiveRunner(
            protocol_engine=protocol_engine,
            hardware_api=hardware_api,
        )
        protocol_live_runner = protocol_runner.LiveRunner(
            protocol_engine=protocol_engine,
            hardware_api=hardware_api,
        )
        json_or_python_runner = None
        if protocol_config:
            json_or_python_runner = protocol_runner.create_protocol_runner(
                protocol_config=protocol_config,
                protocol_engine=protocol_engine,
                hardware_api=hardware_api,
                post_run_hardware_state=post_run_hardware_state,
                drop_tips_after_run=drop_tips_after_run,
            )
        return cls(
            run_id=run_id,
            json_or_python_protocol_runner=json_or_python_runner,
            setup_runner=setup_runner,
            fixit_runner=fixit_runner,
            hardware_api=hardware_api,
            protocol_engine=protocol_engine,
            protocol_live_runner=protocol_live_runner,
            camera_provider=camera_provider,
        )

    async def play(
        self, deck_configuration: Optional[DeckConfigurationType] = None
    ) -> None:
        """Start or resume the run."""
        # todo(mm, 2024-07-09): The deck configuration is set at the same time here for
        # historical reasons. It's unsafe to change the deck configuration mid-run
        # and we're relying on the caller to not do that.
        self._protocol_engine.set_deck_configuration(deck_configuration)
        self._protocol_engine.play()

    async def run(
        self,
        deck_configuration: DeckConfigurationType,
        protocol_source: Optional[ProtocolSource] = None,
        run_time_param_values: Optional[PrimitiveRunTimeParamValuesType] = None,
    ) -> EngineRunResult:
        """Start the run."""
        if self._protocol_runner:
            return await self._protocol_runner.run(
                deck_configuration=deck_configuration,
                protocol_source=protocol_source,
                run_time_param_values=run_time_param_values,
            )
        elif self._protocol_live_runner:
            return await self._protocol_live_runner.run(
                deck_configuration=deck_configuration
            )
        else:
            return await self._setup_runner.run(deck_configuration=deck_configuration)

    async def pause(self) -> None:
        """Pause the run."""
        self._protocol_engine.request_pause()

    async def stop(self) -> None:
        """Stop the run."""
        if await self.run_has_started():
            await self._protocol_engine.request_stop()
        else:
            await self.finish(
                drop_tips_after_run=False,
                set_run_status=False,
                post_run_hardware_state=PostRunHardwareState.STAY_ENGAGED_IN_PLACE,
            )

    async def resume_from_recovery(self, reconcile_false_positive: bool) -> None:
        """Resume the run from recovery."""
        await self._protocol_engine.resume_from_recovery(reconcile_false_positive)

    async def finish(
        self,
        error: Optional[Exception] = None,
        drop_tips_after_run: bool = True,
        set_run_status: bool = True,
        post_run_hardware_state: PostRunHardwareState = PostRunHardwareState.HOME_AND_STAY_ENGAGED,
    ) -> None:
        """Finish the run."""
        await self._protocol_engine.finish(
            error=error,
            drop_tips_after_run=drop_tips_after_run,
            set_run_status=set_run_status,
            post_run_hardware_state=post_run_hardware_state,
        )

    async def get_state_summary(self) -> StateSummary:
        """Get protocol run data."""
        return self._protocol_engine.state_view.get_summary()

    async def get_preconditions(self) -> CommandPreconditions:
        """Get the preconditions of a protocol run."""
        return self._protocol_engine.state_view.preconditions.get_precondition()

    async def get_loaded_labware_definitions(self) -> List[LabwareDefinition]:
        """Get loaded labware definitions."""
        return self._protocol_engine.state_view.labware.get_loaded_labware_definitions()

    async def get_run_time_parameters(self) -> List[RunTimeParameter]:
        """Get the list of run time parameters defined in the protocol, if any.

        This returns a list of all run time parameters with their validated definitions
        and client-requested values. Will always be empty before loading the runner.

        If there was an error during RTP definition validation, then this list will
        contain the parameter definitions that were validated before the error occurred.
        These parameters' values will be default values.

        If all definitions validated successfully but an error occurred while
        setting the RTP values with those sent by the client, then only the parameters
        whose values were successfully set will have the client-requested values while
        the others will contain the default values.
        """
        return (
            []
            if self._protocol_runner is None
            else self._protocol_runner.run_time_parameters
        )

    async def get_all_command_annotations(self) -> List[CommandAnnotation]:
        """Get the list of command annotations defined in the protocol, if any."""
        return self._protocol_engine.state_view.commands.get_all_command_annotations()

    async def get_total_command_annotations_count(self) -> int:
        """Get the total number of command annotations defined in the protocol, if any."""
        return len(
            self._protocol_engine.state_view.commands.get_all_command_annotations()
        )

    async def get_command_annotation(self, annotation_id: str) -> CommandAnnotation:
        """Get the command annotation by ID."""
        return self._protocol_engine.state_view.commands.get_command_annotation(
            annotation_id
        )

    async def get_current_command(self) -> Optional[CommandPointer]:
        """Get the "current" command, if any."""
        return self._protocol_engine.state_view.commands.get_current()

    async def get_most_recently_finalized_command(self) -> Optional[CommandPointer]:
        """Get the most recently finalized command, if any."""
        most_recently_finalized_command = self._protocol_engine.state_view.commands.get_most_recently_finalized_command()
        return (
            CommandPointer(
                command_id=most_recently_finalized_command.command.id,
                command_key=most_recently_finalized_command.command.key,
                created_at=most_recently_finalized_command.command.createdAt,
                index=most_recently_finalized_command.index,
            )
            if most_recently_finalized_command
            else None
        )

    async def get_command_slice(
        self, cursor: Optional[int], length: int, include_fixit_commands: bool
    ) -> JsonCommandSlice:
        """Get a slice of run commands.

        Args:
            cursor: Requested index of first command in the returned slice.
            length: Length of slice to return.
            include_fixit_commands: Get all command intents.
        """
        return self._protocol_engine.state_view.commands.get_slice(
            cursor=cursor, length=length, include_fixit_commands=include_fixit_commands
        )

    async def get_length(self) -> int:
        """Get the length of all elements added to the history."""
        return self._protocol_engine.state_view.commands.get_length()

    async def get_commands_deleted(self) -> bool:
        """Get the status of command deletion."""
        return self._commands_deleted

    async def delete_command_slice_end(self, length: int) -> None:
        """Delete the end of the command history up to a given length."""
        self._commands_deleted = True
        self._protocol_engine.state_view.commands.delete_end_slice(length)

    async def get_command_annotations_slice(
        self, cursor: int, length: int
    ) -> CommandAnnotationsSlice:
        """Get a slice of command annotations in the run."""
        return self._protocol_engine.state_view.commands.get_command_annotations_slice(
            cursor=cursor, length=length
        )

    async def get_command_error_slice(
        self,
        cursor: int,
        length: int,
    ) -> CommandErrorSlice:
        """Get a slice of run commands errors.

        Args:
            cursor: Requested index of first error in the returned slice.
                If the cursor is omitted, a cursor will be selected automatically
                based on the last error occurence.
            length: Length of slice to return.
        """
        return self._protocol_engine.state_view.commands.get_errors_slice(
            cursor=cursor, length=length
        )

    async def get_command_recovery_target(self) -> Optional[CommandPointer]:
        """Get the current error recovery target."""
        return self._protocol_engine.state_view.commands.get_recovery_target()

    async def get_command(self, command_id: str) -> Command:
        """Get a run's command by ID."""
        return self._protocol_engine.state_view.commands.get(command_id=command_id)

    async def get_all_commands(self) -> List[Command]:
        """Get all run commands."""
        return self._protocol_engine.state_view.commands.get_all()

    async def get_command_errors(self) -> List[ErrorOccurrence]:
        """Get all run command errors."""
        return self._protocol_engine.state_view.commands.get_all_errors()

    async def get_run_status(self) -> EngineStatus:
        """Get the current execution status of the engine."""
        return self._protocol_engine.state_view.commands.get_status()

    async def get_is_run_terminal(self) -> bool:
        """Get whether engine is in a terminal state."""
        return self._protocol_engine.state_view.commands.get_is_terminal()

    async def get_camera_capture_image_settings(
        self,
    ) -> Dict[str, Any]:
        """Get camera capture image settings."""
        return {
            "camera_id": self._protocol_engine.state_view.camera.get_camera_id(),
            "resolution": self._protocol_engine.state_view.camera.get_resolution(),
            "zoom": self._protocol_engine.state_view.camera.get_zoom(),
            "pan": self._protocol_engine.state_view.camera.get_pan(),
            "contrast": self._protocol_engine.state_view.camera.get_contrast(),
            "brightness": self._protocol_engine.state_view.camera.get_brightness(),
            "saturation": self._protocol_engine.state_view.camera.get_saturation(),
        }

    async def run_has_started(self) -> bool:
        """Get whether the run has started."""
        return self._protocol_engine.state_view.commands.has_been_played()

    async def run_has_stopped(self) -> bool:
        """Get whether the run has stopped."""
        return self._protocol_engine.state_view.commands.get_is_stopped()

    async def add_labware_offset(
        self, request: LabwareOffsetCreate | LegacyLabwareOffsetCreate
    ) -> LabwareOffset:
        """Add a new labware offset to state."""
        return self._protocol_engine.add_labware_offset(request)

    async def add_labware_definition(self, definition: LabwareDefinition) -> LabwareUri:
        """Add a new labware definition to state."""
        return self._protocol_engine.add_labware_definition(definition)

    async def add_camera_enablement_settings(
        self,
        enablement_settings: CameraSettings,
    ) -> CameraSettings:
        """Add new camera enablement settings."""
        return self._protocol_engine.add_camera_enablement_settings(enablement_settings)

    async def add_camera_capture_image_settings(
        self,
        camera_id: Optional[str] = None,
        resolution: Optional[Tuple[int, int]] = None,
        zoom: Optional[float] = None,
        pan: Optional[Tuple[int, int]] = None,
        contrast: Optional[float] = None,
        brightness: Optional[float] = None,
        saturation: Optional[float] = None,
    ) -> None:
        """Add new camera capture image settings."""
        self._protocol_engine.add_camera_capture_image_settings_to_state(
            camera_id, resolution, zoom, pan, contrast, brightness, saturation
        )

    async def add_command_and_wait_for_interval(
        self,
        command: CommandCreate,
        wait_until_complete: bool = False,
        timeout: Optional[int] = None,
        failed_command_id: Optional[str] = None,
    ) -> Command:
        """Add a new command to execute and wait for it to complete if needed."""
        added_command = self._protocol_engine.add_command(
            request=command, failed_command_id=failed_command_id
        )
        if wait_until_complete:
            timeout_sec = None if timeout is None else timeout / 1000.0
            with move_on_after(timeout_sec):
                await self._protocol_engine.wait_for_command(added_command.id)
        return added_command

    async def estop(self) -> None:
        """Handle an E-stop event from the hardware API."""
        return self._protocol_engine.estop()

    async def asynchronous_module_error(
        self,
        module_model: HardwareModuleModel,
        module_serial: str | None,
        error: EnumeratedError | None = None,
    ) -> bool:
        """Handle an asynchronous module error reported by hardware.

        If this function returns true, the caller should call finish() immediately; if it returns
        False, the caller should not call finish() until it otherwise would.
        """
        return await self._protocol_engine.async_module_error(
            module_model=ModuleModel.from_hardware(module_model),
            serial=module_serial,
            error=error,
        )

    async def module_disconnected(
        self, module_model: HardwareModuleModel, module_serial: str | None
    ) -> bool:
        """Handle an unexpected module disconnection.

        If this function returns true, the caller should call finish() immediately; if it returns
        False, the caller should not call finish() until it otherwise would.
        """
        return await self._protocol_engine.module_disconnected(
            module_model=ModuleModel.from_hardware(module_model), serial=module_serial
        )

    async def use_attached_modules(
        self, modules_by_id: Dict[str, HardwareModuleAPI]
    ) -> None:
        """Load attached modules directly into state, without locations."""
        await self._protocol_engine.use_attached_modules(modules_by_id=modules_by_id)

    def get_protocol_runner(self) -> Optional[Union[JsonRunner, PythonAndLegacyRunner]]:
        """Get run's protocol runner if any, if not return None."""
        return self._protocol_runner

    async def load(
        self,
        protocol_source: ProtocolSource,
        run_time_param_values: Optional[PrimitiveRunTimeParamValuesType],
        run_time_param_paths: Optional[CSVRuntimeParamPaths],
        parse_mode: ParseMode,
    ) -> None:
        """Load a json/python protocol."""
        assert self._protocol_runner is not None
        if isinstance(self._protocol_runner, JsonRunner):
            await self._protocol_runner.load(protocol_source=protocol_source)
        elif isinstance(self._protocol_runner, PythonAndLegacyRunner):
            python_parse_mode = self._map_parse_mode_to_python_parse_mode(parse_mode)
            await self._protocol_runner.load(
                protocol_source=protocol_source,
                # Conservatively assume that we're re-running a protocol that
                # was uploaded before we added stricter validation, and that
                # doesn't conform to the new rules.
                python_parse_mode=python_parse_mode,
                run_time_param_values=run_time_param_values,
                run_time_param_paths=run_time_param_paths,
            )

    async def get_is_okay_to_clear(self) -> bool:
        """Get whether the engine is stopped or sitting idly, so it could be removed."""
        return self._protocol_engine.state_view.commands.get_is_okay_to_clear()

    def prepare(self) -> None:
        """Prepare live runner for a run."""
        self._protocol_live_runner.prepare()

    def get_robot_type(self) -> RobotType:
        """Get engine robot type."""
        return self._protocol_engine.state_view.config.robot_type

    def get_deck_type(self) -> DeckType:
        """Get engine deck type."""
        return self._protocol_engine.state_view.config.deck_type

    async def get_nozzle_maps(self) -> Mapping[str, NozzleMapInterface]:
        """Get current nozzle maps keyed by pipette id."""
        return self._protocol_engine.state_view.pipettes.get_nozzle_configurations()

    async def get_tip_attached(self) -> Dict[str, bool]:
        """Get current tip state keyed by pipette id."""

        def has_tip_attached(pipette_id: str) -> bool:
            return (
                self._protocol_engine.state_view.pipettes.get_attached_tip(pipette_id)
                is not None
            )

        pipette_ids = (
            pipette.id
            for pipette in self._protocol_engine.state_view.pipettes.get_all()
        )
        return {pipette_id: has_tip_attached(pipette_id) for pipette_id in pipette_ids}

    async def set_error_recovery_policy(self, policy: ErrorRecoveryPolicy) -> None:
        """Create error recovery policy for the run."""
        self._protocol_engine.set_error_recovery_policy(policy)

    async def get_flex_stacker_substate(self) -> Mapping[str, FlexStackerSubState]:
        """Get current (if any) Flex Stacker Substates keyed by module id."""
        modules = self._protocol_engine.state_view.modules.get_all()
        stackers: Dict[str, FlexStackerSubState] = {}
        for module in modules:
            if module.model == ModuleModel.FLEX_STACKER_MODULE_V1:
                stackers[module.id] = (
                    self._protocol_engine.state_view.modules.get_flex_stacker_substate(
                        module.id
                    )
                )
        return stackers

    async def command_generator(self) -> AsyncGenerator[str, None]:
        """Yield next command to execute."""
        while True:
            try:
                # TODO(tz, 6-26-2024): avoid using private accessor in a follow up pr.
                command_id = await self._protocol_engine._state_store.wait_for(
                    condition=self._protocol_engine.state_view.commands.get_next_to_execute
                )
                # Assert for type hinting. This is valid because the wait_for() above
                # only returns when the value is truthy.
                assert command_id is not None
                yield command_id
            except RunStoppedError:
                # There are no more commands that we should execute, either because the run has
                # completed on its own, or because a client requested it to stop.
                break

    @staticmethod
    def _map_parse_mode_to_python_parse_mode(parse_mode: ParseMode) -> PythonParseMode:
        if parse_mode == ParseMode.NORMAL:
            return PythonParseMode.NORMAL
        elif parse_mode == ParseMode.ALLOW_LEGACY_METADATA_AND_REQUIREMENTS:
            return PythonParseMode.ALLOW_LEGACY_METADATA_AND_REQUIREMENTS
        else:
            raise UnknownProtocolParseMode()

    async def clear_command_history(self) -> None:
        """Force cleanup of command history."""
        self._protocol_engine.clear_command_history()
