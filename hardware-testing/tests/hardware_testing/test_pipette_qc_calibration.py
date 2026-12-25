"""Diagnostic measurements must preserve the calibration used during LPC."""

import asyncio
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Optional
from unittest.mock import AsyncMock, MagicMock, call

import pytest

from opentrons.calibration_storage.types import CalibrationStatus, SourceType
from opentrons.hardware_control import ot3_calibration
from opentrons.hardware_control.instruments.ot3.instrument_calibration import (
    PipetteOffsetByPipetteMount,
)
from opentrons.hardware_control.types import InstrumentProbeType, OT3Mount
from opentrons.types import Point
from hardware_testing.data.csv_report import CSVReport, CSVResult, CSVSection
from hardware_testing.production_qc_protocols import pipette_assembly_qc_ot3 as qc


@pytest.mark.parametrize("pipette_type", list(qc.PIPETTE_TYPES))
@pytest.mark.parametrize("run_assembly", [True, False])
def test_analysis_declares_lpc_reference_before_dut(
    pipette_type: str, run_assembly: bool
) -> None:
    """Keep the right P1000S first for LPC, including single-channel DUTs."""
    ctx = MagicMock()
    ctx.params.pipette_type = pipette_type
    ctx.params.skip_liquid_probe = True
    qc._load_analysis_pipettes(ctx, run_assembly=run_assembly)
    expected = [call("flex_1channel_1000", "right")] if run_assembly else []
    assert ctx.load_instrument.call_args_list == expected + [call(pipette_type, "left")]


@dataclass
class CalibrationPipette:
    """Expose the same calibration property as the hardware pipette."""

    _pipette_offset: PipetteOffsetByPipetteMount

    @property
    def pipette_offset(self) -> PipetteOffsetByPipetteMount:
        """Return the currently applied calibration."""
        return self._pipette_offset


@pytest.fixture
def setup(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Use the real non-saving finder with mocked motion and persistent writes."""
    original = PipetteOffsetByPipetteMount(
        offset=Point(-0.0234, -1.0547, 0.1473),
        source=SourceType.user,
        status=CalibrationStatus(),
        last_modified=datetime(2026, 12, 8, tzinfo=timezone.utc),
    )
    pipette = CalibrationPipette(original)
    right = CalibrationPipette(replace(original, offset=Point(1, 2, 3)))
    hardware = MagicMock()
    hardware.hardware_pipettes = {
        OT3Mount.LEFT.to_mount(): pipette,
        OT3Mount.RIGHT.to_mount(): right,
    }
    hardware.is_simulator = False
    hardware.config.calibration.probe_length = 44.5

    async def reset(mount: OT3Mount) -> None:
        assert mount == OT3Mount.LEFT
        pipette._pipette_offset = replace(original, offset=Point())

    hardware.reset_instrument_offset = AsyncMock(side_effect=reset)
    hardware.retract = AsyncMock()
    hardware.save_instrument_offset = AsyncMock(
        side_effect=AssertionError("Diagnostics must not save calibration")
    )
    measure = AsyncMock(return_value=Point(-1.34, -1.57, 0.20))
    monkeypatch.setattr(ot3_calibration, "_calibrate_mount", measure)
    monkeypatch.setattr(qc, "_ACTIVE_QC_TRACE", None)
    return SimpleNamespace(
        hardware=hardware,
        pipette=pipette,
        original=original,
        right=right,
        right_original=right.pipette_offset,
        measure=measure,
    )


@pytest.mark.parametrize("probe", list(InstrumentProbeType))
def test_measurement_returns_result_without_changing_calibration(
    setup: SimpleNamespace, probe: InstrumentProbeType
) -> None:
    """Both probes return measured values and retain all saved metadata."""
    result = asyncio.run(
        qc._calibrate_pipette_patch(setup.hardware, OT3Mount.LEFT, probe)
    )
    assert result == Point(-1.34, -1.57, 0.20)
    assert setup.pipette.pipette_offset is setup.original
    assert setup.right.pipette_offset is setup.right_original
    setup.hardware.save_instrument_offset.assert_not_awaited()
    setup.hardware.retract.assert_awaited_once_with(OT3Mount.LEFT)
    setup.hardware.home.assert_not_called()
    setup.hardware.remove_tip.assert_called_once_with(OT3Mount.LEFT)


@pytest.mark.parametrize(
    "error",
    [
        qc.CalibrationStructureNotFoundError(-1.0, 0.0),
        qc.EdgeNotFoundError("left", 0.1),
        qc.StallOrCollisionDetectedError(),
        RuntimeError("unexpected measurement failure"),
        asyncio.CancelledError(),
    ],
)
def test_measurement_failure_restores_calibration(
    setup: SimpleNamespace, error: BaseException
) -> None:
    """Expected faults, unexpected faults and cancellation leave LPC intact."""
    setup.measure.side_effect = error
    with pytest.raises(type(error)) as raised:
        asyncio.run(
            qc._calibrate_pipette_patch(
                setup.hardware, OT3Mount.LEFT, InstrumentProbeType.SECONDARY
            )
        )
    assert raised.value is error
    assert setup.pipette.pipette_offset is setup.original
    setup.hardware.save_instrument_offset.assert_not_awaited()
    setup.hardware.retract.assert_awaited_once_with(OT3Mount.LEFT)
    setup.hardware.home.assert_not_called()


def test_measurement_retract_failure_still_restores_calibration(
    setup: SimpleNamespace,
) -> None:
    """A cleanup failure cannot leave the temporary default calibration active."""
    setup.hardware.retract.side_effect = RuntimeError("retract failed")
    with pytest.raises(RuntimeError, match="retract failed"):
        asyncio.run(
            qc._calibrate_pipette_patch(
                setup.hardware, OT3Mount.LEFT, InstrumentProbeType.PRIMARY
            )
        )
    assert setup.pipette.pipette_offset is setup.original
    setup.hardware.save_instrument_offset.assert_not_awaited()


@pytest.mark.parametrize("failure", [None, "move", "read", "retract"])
def test_square_uses_temporary_measurement_and_restores_calibration(
    setup: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, failure: Optional[str]
) -> None:
    """Square motion uses the measurement; every exit restores the LPC basis."""
    api = MagicMock()
    api.hardware_pipettes = setup.hardware.hardware_pipettes
    api.gantry_position.return_value = Point(0, 0, 200)
    measured = Point(-1.34, -1.57, 0.20)

    def check(*args: Any, **kwargs: Any) -> None:
        assert setup.pipette.pipette_offset.offset == measured
        assert (
            setup.pipette.pipette_offset.last_modified == setup.original.last_modified
        )
        if failure == "move":
            raise RuntimeError("move failed")

    def read(*args: Any) -> float:
        assert setup.pipette.pipette_offset.offset == measured
        if failure == "read":
            raise RuntimeError("read failed")
        return 22.0

    api.move_to.side_effect = check
    if failure == "retract":
        api.retract.side_effect = RuntimeError("retract failed")
    monkeypatch.setattr(qc, "_read_and_average", read)
    cfg = SimpleNamespace(mount=OT3Mount.LEFT)
    if failure is None:
        assert qc._read_calibration_square(api, cfg, qc.SensorId.S1, measured) == 22.0
    else:
        with pytest.raises(RuntimeError, match=f"{failure} failed"):
            qc._read_calibration_square(api, cfg, qc.SensorId.S1, measured)
    assert setup.pipette.pipette_offset is setup.original
    assert setup.right.pipette_offset is setup.right_original
    api.save_instrument_offset.assert_not_called()
    api.retract.assert_called_once_with(OT3Mount.LEFT)


def test_full_capacitance_diagnostic_reports_measurements_and_restores_lpc(
    setup: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rear and front trials and square checks do not alter later pickup geometry."""
    measurements = [
        Point(-0.10, -1.00, 0.20),
        Point(-0.12, -1.01, 0.21),
        Point(-1.34, -1.57, 0.20),
        Point(-1.33, -1.58, 0.19),
    ]
    setup.measure.side_effect = measurements
    api = MagicMock()
    api.is_simulator = False
    api.hardware_pipettes = setup.hardware.hardware_pipettes
    api.config.calibration.probe_length = 44.5
    api.gantry_position.return_value = Point(0, 0, 200)
    api._calibrate_pipette.side_effect = lambda mount, probe: asyncio.run(
        qc._calibrate_pipette_patch(setup.hardware, mount, probe)
    )
    square_offsets = []

    def read(*args: Any) -> float:
        if setup.pipette.pipette_offset is setup.original:
            return 14.0
        square_offsets.append(setup.pipette.pipette_offset.offset)
        return 22.0

    monkeypatch.setattr(qc, "_read_and_average", read)
    report = CSVReport(
        "calibration-test",
        [CSVSection("DIAGNOSTICS", qc.build_diagnostics_csv_lines(8))],
        dont_write_to_disk=True,
    )
    cfg = SimpleNamespace(mount=OT3Mount.LEFT, pipette_channels=8)
    qc._test_cap_sensors(api, report, "DIAGNOSTICS", MagicMock(), cfg)
    for sensor, results in [("S0", measurements[:2]), ("S1", measurements[2:])]:
        for trial, result in enumerate(results):
            assert report["DIAGNOSTICS"][f"probe-slot-{sensor}-{trial}"].data == list(
                result
            )
    assert report["DIAGNOSTICS"]["diagnostic-capacitance"].data == [CSVResult.PASS]
    assert square_offsets == [measurements[1], measurements[3]]
    assert setup.pipette.pipette_offset is setup.original
    setup.hardware.save_instrument_offset.assert_not_awaited()
    api.save_instrument_offset.assert_not_called()
