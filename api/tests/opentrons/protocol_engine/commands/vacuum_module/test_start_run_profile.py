"""Test Vacuum Module run profile command implementation."""

from typing import List, Union

from decoy import Decoy, matchers
from typing_extensions import cast

from opentrons.hardware_control.modules import VacuumModule
from opentrons.hardware_control.modules.types import (
    VacuumModuleCycle,
    VacuumModulePowerStep,
    VacuumModulePressureStep,
)
from opentrons.protocol_engine.actions import (
    Action,
    ActionDispatcher,
    ApplyTaskStateUpdateAction,
    StartTaskAction,
)
from opentrons.protocol_engine.commands import vacuum_module as vm_commands
from opentrons.protocol_engine.commands.command import SuccessData
from opentrons.protocol_engine.commands.vacuum_module.start_run_profile import (
    ProfileType,
    StartRunProfileImpl,
    StartRunProfileParams,
    VacuumModuleProfileCycle,
    VacuumModuleProfilePowerStep,
    VacuumModuleProfilePressureStep,
)
from opentrons.protocol_engine.execution import EquipmentHandler, TaskHandler
from opentrons.protocol_engine.resources import ModelUtils
from opentrons.protocol_engine.state import update_types
from opentrons.protocol_engine.state.module_substates import (
    VacuumModuleId,
    VacuumModuleSubState,
)
from opentrons.protocol_engine.state.state import StateView
from opentrons.protocol_engine.types.tasks import Task


async def test_start_run_profile(
    decoy: Decoy,
    state_view: StateView,
    equipment: EquipmentHandler,
    real_task_handler: TaskHandler,
    action_dispatcher: ActionDispatcher,
    model_utils: ModelUtils,
) -> None:
    """It should be able to execute the specified module's profile run."""
    subject = StartRunProfileImpl(
        state_view=state_view,
        equipment=equipment,
        task_handler=real_task_handler,
        model_utils=model_utils,
    )

    cycle_power_step = VacuumModuleProfilePowerStep(
        enablePump=True,
        holdTimeSeconds=49,
        holdTimeMinutes=48,
        rampRate=2,
        timeoutSeconds=8,
        ventAfter=False,
        percentPower=78,
    )
    cycle_pressure_step = VacuumModuleProfilePressureStep(
        enablePump=True,
        holdTimeSeconds=333,
        holdTimeMinutes=332,
        rampRate=3,
        timeoutSeconds=6,
        ventAfter=True,
        gaugePressureMbar=-400,
    )

    step_data: ProfileType = [
        VacuumModuleProfilePowerStep(
            enablePump=True,
            holdTimeSeconds=100,
            holdTimeMinutes=101,
            rampRate=1,
            timeoutSeconds=7,
            ventAfter=True,
            percentPower=49,
        ),
        VacuumModuleProfilePressureStep(
            enablePump=True,
            holdTimeSeconds=100,
            holdTimeMinutes=101,
            rampRate=1,
            timeoutSeconds=7,
            ventAfter=True,
            gaugePressureMbar=51,
        ),
        VacuumModuleProfileCycle(
            steps=[cycle_pressure_step, cycle_power_step], repetitions=2
        ),
    ]

    vm_power_step = cast(VacuumModuleProfilePowerStep, step_data[0])
    vm_pressure_step = cast(VacuumModuleProfilePressureStep, step_data[1])
    vm_cycle = cast(VacuumModuleProfileCycle, step_data[2])
    expected_hc_steps: List[
        Union[VacuumModulePowerStep, VacuumModulePressureStep, VacuumModuleCycle]
    ] = [
        VacuumModulePowerStep(
            enable_pump=vm_power_step.enablePump,
            hold_time_seconds=vm_power_step.holdTimeSeconds,
            hold_time_minutes=vm_power_step.holdTimeMinutes,
            ramp_rate=vm_power_step.rampRate,
            timeout_seconds=vm_power_step.timeoutSeconds,
            vent_after=vm_power_step.ventAfter,
            percent_power=vm_power_step.percentPower,
        ),
        VacuumModulePressureStep(
            enable_pump=vm_pressure_step.enablePump,
            hold_time_seconds=vm_pressure_step.holdTimeSeconds,
            hold_time_minutes=vm_pressure_step.holdTimeMinutes,
            ramp_rate=vm_pressure_step.rampRate,
            timeout_seconds=vm_pressure_step.timeoutSeconds,
            vent_after=vm_pressure_step.ventAfter,
            gauge_pressure_mbar=vm_pressure_step.gaugePressureMbar,
        ),
        VacuumModuleCycle(
            steps=[
                VacuumModulePressureStep(
                    enable_pump=cycle_pressure_step.enablePump,
                    hold_time_seconds=cycle_pressure_step.holdTimeSeconds,
                    hold_time_minutes=cycle_pressure_step.holdTimeMinutes,
                    ramp_rate=cycle_pressure_step.rampRate,
                    timeout_seconds=cycle_pressure_step.timeoutSeconds,
                    vent_after=cycle_pressure_step.ventAfter,
                    gauge_pressure_mbar=cycle_pressure_step.gaugePressureMbar,
                ),
                VacuumModulePowerStep(
                    enable_pump=cycle_power_step.enablePump,
                    hold_time_seconds=cycle_power_step.holdTimeSeconds,
                    hold_time_minutes=cycle_power_step.holdTimeMinutes,
                    ramp_rate=cycle_power_step.rampRate,
                    timeout_seconds=cycle_power_step.timeoutSeconds,
                    vent_after=cycle_power_step.ventAfter,
                    percent_power=cycle_power_step.percentPower,
                ),
            ],
            repetitions=vm_cycle.repetitions,
            vent_after=vm_cycle.ventAfter,
        ),
    ]

    data = StartRunProfileParams(
        moduleId="input-vacuum_module-id",
        profile=step_data,
        ventAfter=True,
        taskId="task-id",
    )
    expected_result = vm_commands.StartRunProfileResult(taskId="task-id")

    vm_module_substate = decoy.mock(cls=VacuumModuleSubState)
    vm_hardware = decoy.mock(cls=VacuumModule)

    decoy.when(
        state_view.modules.get_vacuum_module_substate("input-vacuum_module-id")
    ).then_return(vm_module_substate)

    decoy.when(vm_module_substate.module_id).then_return(
        VacuumModuleId("vacuum-module-id")
    )
    decoy.when(model_utils.ensure_id("task-id")).then_return("task-id")

    # Get attached hardware modules
    decoy.when(
        equipment.get_module_hardware_api(VacuumModuleId("vacuum-module-id"))
    ).then_return(vm_hardware)
    decoy.when(vm_hardware.pump_running).then_return(False)

    task: Task | None = None

    def _capture_task(action: Action) -> None:
        nonlocal task
        assert isinstance(action, StartTaskAction)
        task = action.task

    decoy.when(
        action_dispatcher.dispatch(StartTaskAction(task=matchers.Anything()))  # type: ignore[func-returns-value]
    ).then_do(_capture_task)

    result = await subject.execute(data)
    assert task is not None
    # The command reports the pump engaged while the profile is still running.
    assert result.state_update.vacuum_module_state_update != update_types.NO_CHANGE
    assert result.state_update.vacuum_module_state_update.pump_engaged is True

    await task.asyncioTask

    # should call execute_profile w the correct steps
    decoy.verify(
        await vm_hardware.execute_profile(profile=expected_hc_steps, vent_after=True)
    )
    # Hardware reports the pump stopped. ventAfter without equalizeTimeout
    # leaves residual vacuum.
    expected_state_update = update_types.StateUpdate()
    expected_state_update.update_vacuum_module_pump_engaged(
        "input-vacuum_module-id", False
    )
    expected_state_update.update_vacuum_module_residual_vacuum(
        "input-vacuum_module-id", residual_vacuum=True
    )

    assert result == SuccessData(
        public=expected_result,
        state_update=expected_state_update,
    )
    # Hardware agrees the pump stopped. The same update is dispatched again
    # because the command already returned it.
    decoy.verify(
        action_dispatcher.dispatch(
            ApplyTaskStateUpdateAction(state_update=expected_state_update)
        )
    )


async def test_start_run_profile_waits_to_equalize(
    decoy: Decoy,
    state_view: StateView,
    equipment: EquipmentHandler,
    real_task_handler: TaskHandler,
    action_dispatcher: ActionDispatcher,
    model_utils: ModelUtils,
) -> None:
    """It should wait for pressure equalization after the profile when configured."""
    subject = StartRunProfileImpl(
        state_view=state_view,
        equipment=equipment,
        task_handler=real_task_handler,
        model_utils=model_utils,
    )

    step_data: ProfileType = [
        VacuumModuleProfilePressureStep(
            enablePump=True,
            holdTimeSeconds=10,
            gaugePressureMbar=-200,
        ),
    ]

    data = StartRunProfileParams(
        moduleId="input-vacuum_module-id",
        profile=step_data,
        ventAfter=True,
        equalizeTimeout=30,
        taskId="task-id",
    )

    vm_module_substate = decoy.mock(cls=VacuumModuleSubState)
    vm_hardware = decoy.mock(cls=VacuumModule)

    decoy.when(
        state_view.modules.get_vacuum_module_substate("input-vacuum_module-id")
    ).then_return(vm_module_substate)
    decoy.when(vm_module_substate.module_id).then_return(
        VacuumModuleId("vacuum-module-id")
    )
    decoy.when(model_utils.ensure_id("task-id")).then_return("task-id")
    decoy.when(
        equipment.get_module_hardware_api(VacuumModuleId("vacuum-module-id"))
    ).then_return(vm_hardware)
    decoy.when(vm_hardware.pump_running).then_return(False)

    task: Task | None = None

    def _capture_task(action: Action) -> None:
        nonlocal task
        assert isinstance(action, StartTaskAction)
        task = action.task

    decoy.when(
        action_dispatcher.dispatch(StartTaskAction(task=matchers.Anything()))  # type: ignore[func-returns-value]
    ).then_do(_capture_task)

    result = await subject.execute(data)
    assert task is not None
    await task.asyncioTask

    decoy.verify(
        await vm_hardware.wait_for_pressure_equalization(30),
        times=1,
    )
    assert result.public.taskId == "task-id"
    expected_state_update = update_types.StateUpdate()
    expected_state_update.update_vacuum_module_pump_engaged(
        "input-vacuum_module-id", False
    )
    expected_state_update.update_vacuum_module_residual_vacuum(
        "input-vacuum_module-id", residual_vacuum=False
    )
    assert result.state_update == expected_state_update
    decoy.verify(
        action_dispatcher.dispatch(
            ApplyTaskStateUpdateAction(state_update=expected_state_update)
        )
    )


async def test_start_run_profile_clears_pump_without_hardware(
    decoy: Decoy,
    state_view: StateView,
    equipment: EquipmentHandler,
    real_task_handler: TaskHandler,
    action_dispatcher: ActionDispatcher,
    model_utils: ModelUtils,
) -> None:
    """Analysis keeps the pump engaged until the protocol waits for the task.

    A held step enables the pump only for that hold. The end state is applied
    when wait_for_tasks joins the task.
    """
    subject = StartRunProfileImpl(
        state_view=state_view,
        equipment=equipment,
        task_handler=real_task_handler,
        model_utils=model_utils,
    )
    data = StartRunProfileParams(
        moduleId="input-vacuum_module-id",
        profile=[
            VacuumModuleProfilePressureStep(
                enablePump=True,
                holdTimeSeconds=10,
                gaugePressureMbar=-300,
            )
        ],
        ventAfter=True,
        equalizeTimeout=30,
        taskId="task-id",
    )

    vm_module_substate = decoy.mock(cls=VacuumModuleSubState)
    decoy.when(
        state_view.modules.get_vacuum_module_substate("input-vacuum_module-id")
    ).then_return(vm_module_substate)
    decoy.when(vm_module_substate.module_id).then_return(
        VacuumModuleId("vacuum-module-id")
    )
    decoy.when(model_utils.ensure_id("task-id")).then_return("task-id")
    decoy.when(
        equipment.get_module_hardware_api(VacuumModuleId("vacuum-module-id"))
    ).then_return(None)

    task: Task | None = None

    def _capture_task(action: Action) -> None:
        nonlocal task
        assert isinstance(action, StartTaskAction)
        task = action.task

    decoy.when(
        action_dispatcher.dispatch(StartTaskAction(task=matchers.Anything()))  # type: ignore[func-returns-value]
    ).then_do(_capture_task)

    result = await subject.execute(data)
    assert task is not None
    await task.asyncioTask

    running_update = update_types.StateUpdate()
    running_update.update_vacuum_module_pump_engaged("input-vacuum_module-id", True)
    running_update.update_vacuum_module_residual_vacuum(
        "input-vacuum_module-id", residual_vacuum=False
    )
    assert result.state_update == running_update
    decoy.verify(
        action_dispatcher.dispatch(
            ApplyTaskStateUpdateAction(state_update=matchers.Anything())
        ),
        times=0,
    )

    real_task_handler.apply_deferred_state_updates([task.id])
    finished_update = update_types.StateUpdate()
    finished_update.update_vacuum_module_pump_engaged("input-vacuum_module-id", False)
    decoy.verify(
        action_dispatcher.dispatch(
            ApplyTaskStateUpdateAction(state_update=finished_update)
        )
    )


async def test_start_run_profile_indefinite_step_leaves_pump_engaged(
    decoy: Decoy,
    state_view: StateView,
    equipment: EquipmentHandler,
    real_task_handler: TaskHandler,
    action_dispatcher: ActionDispatcher,
    model_utils: ModelUtils,
) -> None:
    """A step with the pump on and no hold time stays engaged in the command update."""
    subject = StartRunProfileImpl(
        state_view=state_view,
        equipment=equipment,
        task_handler=real_task_handler,
        model_utils=model_utils,
    )
    data = StartRunProfileParams(
        moduleId="input-vacuum_module-id",
        profile=[
            VacuumModuleProfilePressureStep(
                enablePump=True,
                gaugePressureMbar=-300,
            )
        ],
        ventAfter=True,
        equalizeTimeout=30,
        taskId="task-id",
    )

    vm_module_substate = decoy.mock(cls=VacuumModuleSubState)
    decoy.when(
        state_view.modules.get_vacuum_module_substate("input-vacuum_module-id")
    ).then_return(vm_module_substate)
    decoy.when(vm_module_substate.module_id).then_return(
        VacuumModuleId("vacuum-module-id")
    )
    decoy.when(model_utils.ensure_id("task-id")).then_return("task-id")
    decoy.when(
        equipment.get_module_hardware_api(VacuumModuleId("vacuum-module-id"))
    ).then_return(None)

    task: Task | None = None

    def _capture_task(action: Action) -> None:
        nonlocal task
        assert isinstance(action, StartTaskAction)
        task = action.task

    decoy.when(
        action_dispatcher.dispatch(StartTaskAction(task=matchers.Anything()))  # type: ignore[func-returns-value]
    ).then_do(_capture_task)

    result = await subject.execute(data)
    assert task is not None
    await task.asyncioTask

    expected_state_update = update_types.StateUpdate()
    expected_state_update.update_vacuum_module_pump_engaged(
        "input-vacuum_module-id", True
    )
    expected_state_update.update_vacuum_module_residual_vacuum(
        "input-vacuum_module-id", residual_vacuum=False
    )
    assert result.state_update == expected_state_update
    decoy.verify(
        action_dispatcher.dispatch(
            ApplyTaskStateUpdateAction(state_update=matchers.Anything())
        ),
        times=0,
    )
