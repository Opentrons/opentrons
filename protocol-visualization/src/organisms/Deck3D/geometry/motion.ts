import { distanceXY, easeInOutCubic, clamp01, lerpVec3 } from './math'

import type { Vec3 } from './types'

/*
 * Motion estimates for the 3D view. Durations are visual, not a simulation of
 * the robot. Axis speeds are copied from DEFAULT_MAX_SPEEDS in
 * api/src/opentrons/config/defaults_ot3.py (mm/s). Other constants are
 * approximate.
 */

/** Horizontal travel speed. Limited by the Y axis (300 mm/s), X is 350 mm/s. */
export const XY_SPEED_MM_S = 300
/** Vertical speed for the high-throughput (1000 and 200 uL) pipette loads. */
export const Z_SPEED_HIGH_THROUGHPUT_MM_S = 35
/** Vertical speed for the low-throughput pipette loads. */
export const Z_SPEED_LOW_THROUGHPUT_MM_S = 100
/** Default aspirate and dispense flow rate used to pace liquid commands, in uL/s. */
export const DEFAULT_FLOW_RATE_UL_S = 300

/** Clearance above the higher of the start and end points on an arc move, in mm. */
const ARC_CLEARANCE_MIN_MM = 25
const ARC_CLEARANCE_MAX_MM = 80
/** Moves shorter than this in XY are a straight vertical move. */
const VERTICAL_ONLY_XY_MM = 0.5

const MIN_COMMAND_MS = 150
const MAX_COMMAND_MS = 4000
const TIP_ACTION_MS = 700
const TOUCH_TIP_MS = 600
const BLOW_OUT_MS = 500
const WAIT_MS = 600
const DELAY_MAX_VIS_MS = 800
const GRIPPER_MOVE_MS = 4000
const STACKER_MOVE_MS = 2200
const MIN_LIQUID_MS = 250
const MIN_TRANSFER_MS = 200

export interface PathSegment {
  start: Vec3
  end: Vec3
  durationMs: number
}

/**
 * What the active command is doing, for effects that are not pure pose: mix
 * wobbles the liquid, and the pipette path drives tip and nozzle state.
 */
export type ActiveOp =
  | { kind: 'none' }
  | { kind: 'move' }
  | {
      kind: 'liquid'
      action: 'aspirate' | 'dispense' | 'mix' | 'blowOut'
      pipetteId: string
      labwareId: string | null
      wellName: string | null
      /** For mix, how many up-and-down cycles to show. */
      repetitions: number
    }
  | { kind: 'tip'; action: 'pickUp' | 'drop'; pipetteId: string }
  | { kind: 'gripper'; labwareId: string }
  | { kind: 'stacker'; action: 'retrieve' | 'store'; moduleId: string }

export interface StepMotion {
  /** Real-time estimate for the step, before playback speed is applied. */
  durationMs: number
  /** Pipette critical-point path. Empty when the pipette does not move. */
  path: PathSegment[]
  op: ActiveOp
}

export interface MotionCommand {
  commandType: string
  params: Record<string, unknown>
}

export interface MotionInput {
  command: MotionCommand
  /** Pipette critical point before the command. Null when unknown. */
  start: Vec3 | null
  /** Pipette critical point after the command. Null when the command does not move it. */
  end: Vec3 | null
  /** Vertical speed for this pipette, in mm/s. */
  zSpeedMmS: number
}

/**
 * Vertical speed for a pipette, from its load name. The 1000 and 200 uL
 * pipettes use the high-throughput gantry load. The rest use the low one.
 */
export function getZSpeedForPipetteName(pipetteName: string | null): number {
  if (pipetteName != null && /^p(1000|200)/.test(pipetteName)) {
    return Z_SPEED_HIGH_THROUGHPUT_MM_S
  }
  return Z_SPEED_LOW_THROUGHPUT_MM_S
}

function clampMs(ms: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, ms))
}

function readNumber(
  params: Record<string, unknown>,
  key: string
): number | null {
  const value = params[key]
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function readString(
  params: Record<string, unknown>,
  key: string
): string | null {
  const value = params[key]
  return typeof value === 'string' ? value : null
}

/** Milliseconds to move a volume at a flow rate, with a floor so tiny volumes still read. */
function liquidDurationMs(
  volumeUl: number,
  flowRateUlS: number,
  floorMs: number
): number {
  const flow = flowRateUlS > 0 ? flowRateUlS : DEFAULT_FLOW_RATE_UL_S
  return Math.max(floorMs, (volumeUl / flow) * 1000)
}

/**
 * Splits a pipette move into retract, travel, and descend segments. The head
 * rises to a safe height, moves in XY, then drops to the target. Short XY moves
 * are a single vertical move.
 */
export function buildPipettePath(
  start: Vec3,
  end: Vec3,
  zSpeedMmS: number
): PathSegment[] {
  const xyDistance = distanceXY(start, end)
  const zSpeed = zSpeedMmS > 0 ? zSpeedMmS : Z_SPEED_LOW_THROUGHPUT_MM_S
  if (xyDistance < VERTICAL_ONLY_XY_MM) {
    const dz = Math.abs(end.z - start.z)
    return dz === 0 ? [] : [{ start, end, durationMs: (dz / zSpeed) * 1000 }]
  }

  const clearance = clampMs(
    xyDistance * 0.25,
    ARC_CLEARANCE_MIN_MM,
    ARC_CLEARANCE_MAX_MM
  )
  const safeZ = Math.max(start.z, end.z) + clearance
  const up: Vec3 = { x: start.x, y: start.y, z: safeZ }
  const over: Vec3 = { x: end.x, y: end.y, z: safeZ }
  return [
    {
      start,
      end: up,
      durationMs: (Math.abs(safeZ - start.z) / zSpeed) * 1000,
    },
    {
      start: up,
      end: over,
      durationMs: (xyDistance / XY_SPEED_MM_S) * 1000,
    },
    {
      start: over,
      end,
      durationMs: (Math.abs(safeZ - end.z) / zSpeed) * 1000,
    },
  ]
}

function pathLengthMs(path: PathSegment[]): number {
  return path.reduce((sum, segment) => sum + segment.durationMs, 0)
}

/**
 * Real-time estimate and pipette path for one command. The path follows the
 * pipette between the poses before and after the command. Durations come from
 * the command type and its parameters.
 */
export function getStepMotion(input: MotionInput): StepMotion {
  const { command, start, end, zSpeedMmS } = input
  const { params } = command
  const none: ActiveOp = { kind: 'none' }
  const pipetteId = readString(params, 'pipetteId')

  switch (command.commandType) {
    case 'moveToWell':
    case 'moveToCoordinates':
    case 'moveToAddressableArea':
    case 'moveToAddressableAreaForDropTip': {
      const path =
        start != null && end != null
          ? buildPipettePath(start, end, zSpeedMmS)
          : []
      // Never clip an arc path below its physical travel time; playback speed
      // scales the whole step proportionally.
      const durationMs = Math.max(MIN_COMMAND_MS, pathLengthMs(path))
      return { durationMs, path, op: { kind: 'move' } }
    }

    case 'pickUpTip':
    case 'dropTip': {
      const path =
        start != null && end != null
          ? buildPipettePath(start, end, zSpeedMmS)
          : []
      const isPickUp = command.commandType === 'pickUpTip'
      return {
        durationMs: Math.max(
          MIN_COMMAND_MS,
          TIP_ACTION_MS + pathLengthMs(path)
        ),
        path,
        op: {
          kind: 'tip',
          action: isPickUp ? 'pickUp' : 'drop',
          pipetteId: pipetteId ?? '',
        },
      }
    }

    case 'aspirate':
    case 'dispense':
    case 'mix':
    case 'blowOut': {
      const path =
        start != null && end != null
          ? buildPipettePath(start, end, zSpeedMmS)
          : []
      const volume = readNumber(params, 'volume') ?? 0
      const flowRate = readNumber(params, 'flowRate') ?? DEFAULT_FLOW_RATE_UL_S
      const repetitions = readNumber(params, 'repetitions') ?? 1
      const isMix = command.commandType === 'mix'
      const isBlowOut = command.commandType === 'blowOut'
      const actionMs = isBlowOut
        ? BLOW_OUT_MS
        : isMix
          ? clampMs(
              repetitions * 2 * liquidDurationMs(volume, flowRate, 0),
              MIN_COMMAND_MS * 4,
              MAX_COMMAND_MS
            )
          : clampMs(
              liquidDurationMs(volume, flowRate, MIN_LIQUID_MS),
              MIN_LIQUID_MS,
              MAX_COMMAND_MS
            )
      return {
        durationMs: pathLengthMs(path) + actionMs,
        path,
        op: {
          kind: 'liquid',
          action: isMix
            ? 'mix'
            : isBlowOut
              ? 'blowOut'
              : (command.commandType as 'aspirate' | 'dispense'),
          pipetteId: pipetteId ?? '',
          labwareId: readString(params, 'labwareId'),
          wellName: readString(params, 'wellName'),
          repetitions,
        },
      }
    }

    case 'touchTip':
      return { durationMs: TOUCH_TIP_MS, path: [], op: { kind: 'move' } }

    case 'moveLabware': {
      const labwareId = readString(params, 'labwareId') ?? ''
      return {
        durationMs: GRIPPER_MOVE_MS,
        path: [],
        op: { kind: 'gripper', labwareId },
      }
    }

    case 'flexStacker/retrieve':
    case 'flexStacker/store': {
      const moduleId = readString(params, 'moduleId') ?? ''
      return {
        durationMs: STACKER_MOVE_MS,
        path: [],
        op: {
          kind: 'stacker',
          action:
            command.commandType === 'flexStacker/retrieve'
              ? 'retrieve'
              : 'store',
          moduleId,
        },
      }
    }

    case 'delay':
      return {
        durationMs: DELAY_MAX_VIS_MS,
        path: [],
        op: none,
      }

    case 'waitForTemperature':
    case 'waitForLidTemperature':
    case 'waitForTemperatureReached':
    case 'awaitTemperature':
    case 'setTemperature':
    case 'deactivate':
    case 'setTargetBlockTemperature':
    case 'setTargetLidTemperature':
    case 'closeLid':
    case 'openLid':
    case 'latchOpen':
    case 'latchClose':
    case 'engageMagnet':
    case 'disengageMagnet':
    case 'setShake':
      return { durationMs: WAIT_MS, path: [], op: none }

    default: {
      return {
        durationMs: clampMs(MIN_TRANSFER_MS, MIN_COMMAND_MS, MAX_COMMAND_MS),
        path: [],
        op: none,
      }
    }
  }
}

/**
 * Pipette critical point at `elapsedMs` into a path. Each segment eases in and
 * out, so the head stops briefly at the corners of an arc. Returns null when
 * there is no path.
 */
export function samplePath(
  path: PathSegment[],
  elapsedMs: number
): Vec3 | null {
  if (path.length === 0) return null
  let remaining = Math.max(0, elapsedMs)
  for (let i = 0; i < path.length; i++) {
    const segment = path[i]
    const isLast = i === path.length - 1
    if (remaining <= segment.durationMs || isLast) {
      const t =
        segment.durationMs <= 0 ? 1 : clamp01(remaining / segment.durationMs)
      return lerpVec3(segment.start, segment.end, easeInOutCubic(t))
    }
    remaining -= segment.durationMs
  }
  return path[path.length - 1].end
}

/**
 * Gripper state during a moveLabware, as a function of progress in [0, 1].
 * The phases run in order: approach, close jaws, lift, carry, lower, open
 * jaws, retreat. The labware only moves while the gripper holds it.
 */
export interface GripperFrame {
  /** 1 = head at the gantry, 0 = at the grip point. */
  hover: number
  /** 1 = jaws open, 0 = jaws closed on the labware. */
  jawOpen: number
  /** 0 = labware resting on its surface, 1 = fully lifted. */
  lift: number
  /** 0 = at the source, 1 = at the destination. */
  carry: number
}

const GRIPPER_PHASE = {
  approachEnd: 0.18,
  closeEnd: 0.3,
  liftEnd: 0.4,
  carryEnd: 0.72,
  lowerEnd: 0.82,
  openEnd: 0.92,
} as const

function phaseProgress(t: number, start: number, end: number): number {
  return clamp01((t - start) / (end - start))
}

export function getGripperFrame(progress: number): GripperFrame {
  const t = clamp01(progress)
  const { approachEnd, closeEnd, liftEnd, carryEnd, lowerEnd, openEnd } =
    GRIPPER_PHASE

  if (t < approachEnd) {
    return {
      hover: 1 - easeInOutCubic(phaseProgress(t, 0, approachEnd)),
      jawOpen: 1,
      lift: 0,
      carry: 0,
    }
  }
  if (t < closeEnd) {
    return {
      hover: 0,
      jawOpen: 1 - easeInOutCubic(phaseProgress(t, approachEnd, closeEnd)),
      lift: 0,
      carry: 0,
    }
  }
  if (t < liftEnd) {
    return {
      hover: 0,
      jawOpen: 0,
      lift: easeInOutCubic(phaseProgress(t, closeEnd, liftEnd)),
      carry: 0,
    }
  }
  if (t < carryEnd) {
    return {
      hover: 0,
      jawOpen: 0,
      lift: 1,
      carry: easeInOutCubic(phaseProgress(t, liftEnd, carryEnd)),
    }
  }
  if (t < lowerEnd) {
    return {
      hover: 0,
      jawOpen: 0,
      lift: 1 - easeInOutCubic(phaseProgress(t, carryEnd, lowerEnd)),
      carry: 1,
    }
  }
  if (t < openEnd) {
    return {
      hover: 0,
      jawOpen: easeInOutCubic(phaseProgress(t, lowerEnd, openEnd)),
      lift: 0,
      carry: 1,
    }
  }
  return {
    hover: easeInOutCubic(phaseProgress(t, openEnd, 1)),
    jawOpen: 1,
    lift: 0,
    carry: 1,
  }
}

/**
 * Flex Stacker mechanical phases during `flexStacker/retrieve` and
 * `flexStacker/store`, as a function of linear progress in [0, 1].
 */
export interface StackerFrame {
  /** 0 = shuttle extended at deck column 4, 1 = shuttle retracted inside external hopper. */
  shuttleRetract: number
  /** 0 -> 1 vertical shift of the stored labware stack inside the hopper. */
  elevatorProgress: number
  /** 0 -> 1 horizontal travel of the labware being transferred between hopper and deck. */
  transferXY: number
  /** 0 -> 1 vertical travel of the labware being transferred between hopper and shuttle. */
  transferZ: number
}

export function getStackerFrame(
  action: 'retrieve' | 'store',
  progress: number
): StackerFrame {
  const t = clamp01(progress)
  if (action === 'retrieve') {
    // 1. Retract empty shuttle into hopper (0 -> 0.25)
    if (t < 0.25) {
      return {
        shuttleRetract: easeInOutCubic(phaseProgress(t, 0, 0.25)),
        elevatorProgress: 0,
        transferXY: 0,
        transferZ: 0,
      }
    }
    // 2. Lower bottom labware onto shuttle & lower remaining hopper stack (0.25 -> 0.55)
    if (t < 0.55) {
      const lift = easeInOutCubic(phaseProgress(t, 0.25, 0.55))
      return {
        shuttleRetract: 1,
        elevatorProgress: lift,
        transferXY: 0,
        transferZ: lift,
      }
    }
    // 3. Extend shuttle + labware onto deck column 4 (0.55 -> 0.95)
    const extend = easeInOutCubic(phaseProgress(t, 0.55, 0.95))
    return {
      shuttleRetract: 1 - extend,
      elevatorProgress: 1,
      transferXY: extend,
      transferZ: 1,
    }
  }

  // 'store':
  // 1. Retract shuttle + labware from deck into hopper (0 -> 0.35)
  if (t < 0.35) {
    const retract = easeInOutCubic(phaseProgress(t, 0, 0.35))
    return {
      shuttleRetract: retract,
      elevatorProgress: 0,
      transferXY: retract,
      transferZ: 0,
    }
  }
  // 2. Lift labware into bottom of hopper & push existing hopper stack up (0.35 -> 0.70)
  if (t < 0.7) {
    const lift = easeInOutCubic(phaseProgress(t, 0.35, 0.7))
    return {
      shuttleRetract: 1,
      elevatorProgress: lift,
      transferXY: 1,
      transferZ: lift,
    }
  }
  // 3. Extend empty shuttle back to deck column 4 (0.70 -> 1.0)
  return {
    shuttleRetract: 1 - easeInOutCubic(phaseProgress(t, 0.7, 1)),
    elevatorProgress: 1,
    transferXY: 1,
    transferZ: 1,
  }
}
