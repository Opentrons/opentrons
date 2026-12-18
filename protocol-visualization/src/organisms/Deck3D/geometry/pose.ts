import {
  ABSORBANCE_READER_TYPE,
  getPipetteNameSpecs,
  HEATERSHAKER_MODULE_TYPE,
  MAGNETIC_MODULE_TYPE,
  TEMPERATURE_MODULE_TYPE,
  THERMOCYCLER_MODULE_TYPE,
} from '@opentrons/shared-data'
import {
  EMPTY,
  getLocationTotalVolume,
  getResultingTimelineFrameFromRunCommands,
  TEMPERATURE_DEACTIVATED,
} from '@opentrons/step-generation'

import { GRIPPER_XY_OFFSET, getMountXYOffset } from './gantry'
import { getStepMotion, getZSpeedForPipetteName } from './motion'
import {
  getLabwareDimensionsMm,
  getLabwareFrontLeftBottomOffset,
  getLabwarePlacement,
  getSlotCenter,
  getWellPoints,
} from './placement'
import { EMPTY_POSE } from './types'

import type {
  DeckDefinition,
  Liquid,
  RunTimeCommand,
} from '@opentrons/shared-data'
import type {
  InvariantContext,
  LocationLiquidState,
  ModuleState,
  TimelineFrame,
} from '@opentrons/step-generation'
import type { ActiveOp, StepMotion } from './motion'
import type {
  LabwareVisual,
  ModuleVisual,
  PipetteVisual,
  ScenePose,
  Vec3,
  WellVisual,
} from './types'

/** Height above the deck used when dropping a tip into the trash bin. */
const TRASH_DROP_HEIGHT_MM = 120

interface PoseContext {
  frame: TimelineFrame
  invariantContext: InvariantContext
  deckDefinition: DeckDefinition
}

function getParam(command: RunTimeCommand, key: string): unknown {
  const params = command.params as Record<string, unknown> | undefined
  return params?.[key]
}

function getResult(command: RunTimeCommand): Record<string, unknown> | null {
  return (command.result as Record<string, unknown> | undefined) ?? null
}

function readVec3(value: unknown): Vec3 | null {
  if (value == null || typeof value !== 'object') return null
  const { x, y, z } = value as Record<string, unknown>
  if (typeof x !== 'number' || typeof y !== 'number' || typeof z !== 'number') {
    return null
  }
  return { x, y, z }
}

function getDominantColor(
  liquidState: LocationLiquidState,
  colorByLiquidId: Map<string, string>
): string | null {
  let bestId: string | null = null
  let bestVolume = 0
  for (const [liquidId, entry] of Object.entries(liquidState)) {
    const volume = (entry as { volume: number }).volume
    if (volume > bestVolume) {
      bestVolume = volume
      bestId = liquidId
    }
  }
  return bestId != null ? (colorByLiquidId.get(bestId) ?? null) : null
}

function getModuleStateVisual(
  state: ModuleState
): Omit<ModuleVisual, 'slotId'> {
  const base = {
    lidOpen: 0,
    latchOpen: 0,
    shakeRpm: 0,
    heated: 0,
    magnetEngaged: 0,
  }
  switch (state.type) {
    case THERMOCYCLER_MODULE_TYPE:
      return {
        ...base,
        lidOpen: state.lidOpen === true ? 1 : 0,
        heated: state.currentBlockActivity.type === 'blockDeactivated' ? 0 : 1,
      }
    case HEATERSHAKER_MODULE_TYPE:
      return {
        ...base,
        latchOpen: state.latchOpen === true ? 1 : 0,
        shakeRpm: state.targetSpeed ?? 0,
        heated: state.targetTemp != null ? 1 : 0,
      }
    case MAGNETIC_MODULE_TYPE:
      return { ...base, magnetEngaged: state.engaged ? 1 : 0 }
    case TEMPERATURE_MODULE_TYPE:
      return {
        ...base,
        heated: state.status === TEMPERATURE_DEACTIVATED ? 0 : 1,
      }
    case ABSORBANCE_READER_TYPE:
      return { ...base, lidOpen: state.lidOpen === true ? 1 : 0 }
    default:
      return base
  }
}

/**
 * Where a single command leaves the pipette's critical point, if the command
 * says so. Prefers the engine's own `position` result. Falls back to well
 * geometry for tip pickup and drop, and to trash geometry for tip drops with
 * no labware.
 */
function getCommandPipettePosition(
  command: RunTimeCommand,
  ctx: PoseContext
): Vec3 | null {
  const resultPosition = readVec3(getResult(command)?.position)
  if (resultPosition != null) return resultPosition

  switch (command.commandType) {
    case 'moveToCoordinates':
      return readVec3(getParam(command, 'coordinates'))
    case 'pickUpTip':
    case 'dropTip': {
      const labwareId = getParam(command, 'labwareId')
      const wellName = getParam(command, 'wellName')
      if (typeof labwareId === 'string' && typeof wellName === 'string') {
        // Uses the labware placement at the current frame. Labware rarely moves
        // between a tip pickup or drop and the surrounding moves, so this is a
        // reasonable approximation for the fallback path.
        const placement = getLabwarePlacement({
          labwareId,
          frame: ctx.frame,
          invariantContext: ctx.invariantContext,
          deckDefinition: ctx.deckDefinition,
        })
        const definition = ctx.invariantContext.labwareEntities[labwareId]?.def
        if (placement == null || definition == null) return null
        return (
          getWellPoints(placement.origin, definition, wellName)?.top ?? null
        )
      }
      if (command.commandType === 'dropTip') {
        const trash = Object.values(ctx.invariantContext.trashBinEntities)[0]
        if (trash == null) return null
        const slotId = trash.location.split('cutout')[1]
        const center = getSlotCenter(slotId, ctx.deckDefinition)
        return center != null ? { ...center, z: TRASH_DROP_HEIGHT_MM } : null
      }
      return null
    }
    default:
      return null
  }
}

/**
 * Last known pipette position at or before `index`. Keeps the pipette where it
 * was after commands that do not move it.
 */
function findPipettePosition(
  pipetteId: string,
  commands: RunTimeCommand[],
  index: number,
  ctx: PoseContext
): Vec3 | null {
  for (let i = index; i >= 0; i--) {
    const command = commands[i]
    if (getParam(command, 'pipetteId') !== pipetteId) continue
    const position = getCommandPipettePosition(command, ctx)
    if (position != null) return position
  }
  return null
}

/** Whether a moveLabware command uses the gantry gripper (as opposed to manual). */
function isGripperMoveLabware(command: RunTimeCommand): boolean {
  return (
    command.commandType === 'moveLabware' &&
    getParam(command, 'strategy') !== 'manualMoveWithoutPause'
  )
}

/**
 * Last known gantry carriage XY (left-mount reference) at or before `index`.
 * Tracks whichever instrument moved most recently — either a pipette or the
 * gripper — so the entire carriage stays coherent between steps.
 */
function findGantryXY(
  commands: RunTimeCommand[],
  index: number,
  pipettes: Record<string, PipetteVisual>,
  labware: Record<string, LabwareVisual>,
  ctx: PoseContext
): { x: number; y: number } | null {
  for (let i = index; i >= 0; i--) {
    const command = commands[i]
    if (isGripperMoveLabware(command)) {
      const labwareId = getParam(command, 'labwareId')
      if (typeof labwareId === 'string') {
        const visual = labware[labwareId]
        const entity = ctx.invariantContext.labwareEntities[labwareId]
        if (visual != null && entity != null) {
          const dims = getLabwareDimensionsMm(entity.def)
          const flb = getLabwareFrontLeftBottomOffset(entity.def)
          const centerX = visual.origin.x + flb.x + dims.x / 2
          const centerY = visual.origin.y + flb.y + dims.y / 2
          return {
            x: centerX - GRIPPER_XY_OFFSET.x,
            y: centerY - GRIPPER_XY_OFFSET.y,
          }
        }
      }
      continue
    }
    const pipetteId = getParam(command, 'pipetteId')
    if (typeof pipetteId !== 'string') continue
    const position = getCommandPipettePosition(command, ctx)
    if (position != null) {
      const offset = getMountXYOffset(pipettes[pipetteId]?.mount ?? null)
      return {
        x: position.x - offset.x,
        y: position.y - offset.y,
      }
    }
  }
  return null
}

/**
 * Full scene state after running commands[0..index]. Returns EMPTY_POSE when no
 * command is selected.
 */
export function getScenePose(args: {
  commands: RunTimeCommand[]
  index: number
  invariantContext: InvariantContext
  deckDefinition: DeckDefinition
  liquids: Liquid[]
}): ScenePose {
  const { commands, index, invariantContext, deckDefinition, liquids } = args
  if (index < 0 || index >= commands.length) return EMPTY_POSE

  const { frame: timelineFrame, invariantContext: liveContext } =
    getResultingTimelineFrameFromRunCommands(
      commands.slice(0, index + 1),
      invariantContext
    )
  const frame: TimelineFrame = timelineFrame.robotState
  const ctx: PoseContext = {
    frame,
    invariantContext: liveContext,
    deckDefinition,
  }

  const colorByLiquidId = new Map<string, string>()
  liquids.forEach(liquid => {
    if (liquid.displayColor != null) {
      colorByLiquidId.set(liquid.id, liquid.displayColor)
    }
  })

  const labware: Record<string, LabwareVisual> = {}
  Object.keys(frame.labware).forEach(labwareId => {
    const entity = liveContext.labwareEntities[labwareId]
    const placement = getLabwarePlacement({
      labwareId,
      frame,
      invariantContext: liveContext,
      deckDefinition,
    })
    if (entity == null || placement == null) return

    const wells: Record<string, WellVisual> = {}
    const liquidByWell = frame.liquidState.labware[labwareId] ?? {}
    Object.entries(liquidByWell).forEach(([wellName, liquidState]) => {
      const volumeUl = getLocationTotalVolume(liquidState)
      if (volumeUl > 0) {
        wells[wellName] = {
          volumeUl,
          color: getDominantColor(liquidState, colorByLiquidId),
        }
      }
    })

    const tiprackState = frame.tipState.tipracks[labwareId]
    const tipPresent =
      entity.def.parameters.isTiprack && tiprackState != null
        ? Object.fromEntries(
            Object.entries(tiprackState).map(([wellName, tipState]) => [
              wellName,
              tipState !== EMPTY,
            ])
          )
        : null

    labware[labwareId] = {
      origin: placement.origin,
      slotId: placement.slotId,
      moduleId: placement.moduleId,
      wells,
      tipPresent,
    }
  })

  const modules: Record<string, ModuleVisual> = {}
  Object.entries(frame.modules).forEach(([moduleId, moduleState]) => {
    modules[moduleId] = {
      slotId: moduleState.slot,
      ...getModuleStateVisual(moduleState.moduleState),
    }
  })

  const pipettes: Record<string, PipetteVisual> = {}
  Object.keys(frame.pipettes).forEach(pipetteId => {
    const pipetteState = frame.pipettes[pipetteId]
    const mount = pipetteState?.mount
    pipettes[pipetteId] = {
      mount: mount === 'left' || mount === 'right' ? mount : null,
      hasTip: frame.tipState.pipettes[pipetteId]?.hasTip ?? false,
      nozzles: pipetteState?.nozzles,
      primaryNozzle: pipetteState?.primaryNozzle,
      position: findPipettePosition(pipetteId, commands, index, ctx),
      volumePerTipUl: getVolumePerTipUl(pipetteId, frame, liveContext),
      liquidColor: getPipetteLiquidColor(pipetteId, frame, colorByLiquidId),
    }
  })

  const activeCommand = commands[index]
  const rawActivePipetteId = getParam(activeCommand, 'pipetteId')
  const activePipetteId =
    typeof rawActivePipetteId === 'string' &&
    pipettes[rawActivePipetteId] != null
      ? rawActivePipetteId
      : null
  const gripperLabwareId = isGripperMoveLabware(activeCommand)
    ? ((getParam(activeCommand, 'labwareId') as string | undefined) ?? null)
    : null
  const gantryXY = findGantryXY(commands, index, pipettes, labware, ctx)

  return {
    labware,
    modules,
    pipettes,
    activePipetteId,
    gantryXY,
    gripperLabwareId,
    activeOp: getActiveOp(activeCommand),
  }
}

/** What a command does, for effects beyond the pose itself. */
function getActiveOp(command: RunTimeCommand): ActiveOp {
  return getStepMotion({
    command: {
      commandType: command.commandType,
      params: (command.params ?? {}) as Record<string, unknown>,
    },
    start: null,
    end: null,
    zSpeedMmS: 0,
  }).op
}

/**
 * Motion for the step at `index`, from the pose before it and the pose after
 * it. The pipette path runs from the start pose to the end pose. Callers use
 * the duration to pace the step.
 */
export function getStepMotionFromPoses(args: {
  commands: RunTimeCommand[]
  index: number
  previousPose: ScenePose
  nextPose: ScenePose
  invariantContext: InvariantContext
}): StepMotion {
  const { commands, index, previousPose, nextPose, invariantContext } = args
  const command = commands[index]
  if (command == null) return { durationMs: 0, path: [], op: { kind: 'none' } }

  const pipetteId = getParam(command, 'pipetteId')
  const pipetteKey = typeof pipetteId === 'string' ? pipetteId : null
  const end =
    pipetteKey != null
      ? (nextPose.pipettes[pipetteKey]?.position ?? null)
      : null
  const start =
    pipetteKey != null
      ? (previousPose.pipettes[pipetteKey]?.position ?? null)
      : null
  const pipetteName =
    pipetteKey != null
      ? (invariantContext.pipetteEntities[pipetteKey]?.name ?? null)
      : null

  return getStepMotion({
    command: {
      commandType: command.commandType,
      params: (command.params ?? {}) as Record<string, unknown>,
    },
    start: start ?? end,
    end,
    zSpeedMmS: getZSpeedForPipetteName(pipetteName),
  })
}

/** Liquid held in one channel's tip. Sums the per-tip volumes, then divides by channel count. */
function getVolumePerTipUl(
  pipetteId: string,
  frame: TimelineFrame,
  invariantContext: InvariantContext
): number {
  const liquidByTip = frame.liquidState.pipettes[pipetteId] ?? {}
  let total = 0
  Object.values(liquidByTip).forEach(liquidState => {
    total += getLocationTotalVolume(liquidState)
  })
  const pipetteName = invariantContext.pipetteEntities[pipetteId]?.name ?? null
  const channels =
    pipetteName != null ? (getPipetteNameSpecs(pipetteName)?.channels ?? 1) : 1
  return total / Math.max(1, channels)
}

/** Dominant display color across all tips of a pipette. */
function getPipetteLiquidColor(
  pipetteId: string,
  frame: TimelineFrame,
  colorByLiquidId: Map<string, string>
): string | null {
  const liquidByTip = frame.liquidState.pipettes[pipetteId] ?? {}
  const totalsByLiquidId: Record<string, { volume: number }> = {}
  Object.values(liquidByTip).forEach(liquidState => {
    Object.entries(liquidState).forEach(([liquidId, entry]) => {
      const volume = (entry as { volume: number }).volume
      if (volume > 0) {
        totalsByLiquidId[liquidId] = {
          volume: (totalsByLiquidId[liquidId]?.volume ?? 0) + volume,
        }
      }
    })
  })
  return getDominantColor(totalsByLiquidId, colorByLiquidId)
}
