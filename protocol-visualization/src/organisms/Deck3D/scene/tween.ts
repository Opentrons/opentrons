import { GRIPPER_XY_OFFSET, getMountXYOffset } from '../geometry/gantry'
import { clamp01, easeInOutCubic, lerp, lerpVec3 } from '../geometry/math'
import { getGripperFrame, samplePath } from '../geometry/motion'
import { GRIPPER_IDLE_Z_MM, LABWARE_LIFT_MM } from './sceneStyle'

import type { MutableRefObject } from 'react'
import type { StepMotion } from '../geometry/motion'
import type { ScenePose, Vec3 } from '../geometry/types'

export interface LabwareGripFootprint {
  /** Labware origin to the top-center of the labware, in deck mm. */
  topCenterOffset: Vec3
  /** Labware size in deck mm. */
  size: { x: number; y: number; z: number }
}

/**
 * Animation state shared by all scene objects. Scene objects read this every
 * frame and interpolate from `prev` to `next` along `motion`. Changing the step
 * only rewrites this ref, so React does not re-render the scene on every frame.
 */
export interface SceneTween {
  prev: ScenePose
  next: ScenePose
  /** Motion for the step, including the pipette path and the active operation. */
  motion: StepMotion
  startedAt: number
  durationMs: number
  /** Labware dimensions for gripper kinematics. */
  footprints: Record<string, LabwareGripFootprint>
  /** Deck center, used as the default parked gantry XY before the first move. */
  deckCenter: Vec3
}

export type SceneTweenRef = MutableRefObject<SceneTween>

/** Eased progress in [0, 1] for the current step at time `nowMs`. */
export function getTweenProgress(tween: SceneTween, nowMs: number): number {
  return easeInOutCubic(getTweenLinearProgress(tween, nowMs))
}

/** Unshaped progress in [0, 1]. Used by schedules that ease each phase themselves. */
export function getTweenLinearProgress(
  tween: SceneTween,
  nowMs: number
): number {
  if (tween.durationMs <= 0) return 1
  return clamp01((nowMs - tween.startedAt) / tween.durationMs)
}

/** Time since the step started, in ms. Zero or more. */
export function getTweenElapsedMs(tween: SceneTween, nowMs: number): number {
  return Math.max(0, nowMs - tween.startedAt)
}

/**
 * Eased progress in [0, 1] for the in-place action phase of a step (liquid
 * aspirate/dispense/mix, or tip pickup/drop) AFTER any pipette arc travel
 * completes. Stays 0 while the pipette is still moving along `motion.path`,
 * so liquid never enters/leaves a tip mid-air and tips never vanish before
 * the head descends.
 */
export function getActionProgress(tween: SceneTween, nowMs: number): number {
  const { path, durationMs } = tween.motion
  if (path.length === 0 || durationMs <= 0) {
    return getTweenProgress(tween, nowMs)
  }
  const pathMs = path.reduce((sum, segment) => sum + segment.durationMs, 0)
  if (pathMs <= 0) return getTweenProgress(tween, nowMs)
  const scaledElapsedMs = getTweenLinearProgress(tween, nowMs) * durationMs
  const actionMs = durationMs - pathMs
  if (actionMs <= 0) {
    return scaledElapsedMs >= pathMs ? 1 : 0
  }
  if (scaledElapsedMs <= pathMs) return 0
  return easeInOutCubic(clamp01((scaledElapsedMs - pathMs) / actionMs))
}

/**
 * Critical point of a pipette at `nowMs` during the current step. Follows the
 * arc path when the step moves the pipette, and otherwise interpolates between
 * the poses. Null when the pipette has no known position.
 */
export function getStepPipettePosition(
  tween: SceneTween,
  pipetteId: string,
  nowMs: number
): Vec3 | null {
  const next = tween.next.pipettes[pipetteId]?.position ?? null
  const prev = tween.prev.pipettes[pipetteId]?.position ?? null
  if (next == null) return prev
  if (prev == null) return next
  if (
    tween.motion.path.length > 0 &&
    tween.next.activePipetteId === pipetteId
  ) {
    // Scale elapsed time into the unscaled motion duration so playback speed
    // modifiers speed up or slow down the entire arc without ever clipping it.
    const scaledElapsedMs =
      getTweenLinearProgress(tween, nowMs) * tween.motion.durationMs
    return samplePath(tween.motion.path, scaledElapsedMs) ?? next
  }
  return lerpVec3(prev, next, getTweenProgress(tween, nowMs))
}

export interface StepGantryState {
  /** Gantry carriage XY (left-mount reference) in deck mm. */
  gantryXY: { x: number; y: number }
  /** Active pipette's 3D critical point, when a pipette command is running. */
  activePipetteId: string | null
  activePipettePosition: Vec3 | null
  /** Gripper jaw-center position and state (always present on Flex). */
  gripper: {
    x: number
    y: number
    z: number
    jawOpen: number
    active: boolean
    labwareSizeY: number
  }
}

/**
 * Unified Flex gantry kinematics at `nowMs`. Every instrument mounted on the
 * carriage (left pipette, right pipette, 96-channel pipette, and gripper) plus
 * the gantry X-rail itself reads from this single state so they always translate
 * together in XY.
 */
export function getStepGantryState(
  tween: SceneTween,
  nowMs: number
): StepGantryState {
  const { prev, next, footprints, deckCenter } = tween
  const defaultXY = { x: deckCenter.x, y: deckCenter.y }

  // 1. Active gripper moveLabware: gripper drives the gantry carriage XY.
  const labwareId = next.gripperLabwareId
  const footprint = labwareId != null ? footprints[labwareId] : undefined
  const nextLabware = labwareId != null ? next.labware[labwareId] : undefined
  if (labwareId != null && footprint != null && nextLabware != null) {
    const linearT = getTweenLinearProgress(tween, nowMs)
    const frame = getGripperFrame(linearT)
    const startOrigin = prev.labware[labwareId]?.origin ?? nextLabware.origin

    const startGripX = startOrigin.x + footprint.topCenterOffset.x
    const startGripY = startOrigin.y + footprint.topCenterOffset.y
    const endGripX = nextLabware.origin.x + footprint.topCenterOffset.x
    const endGripY = nextLabware.origin.y + footprint.topCenterOffset.y

    const carryGripX = lerp(startGripX, endGripX, frame.carry)
    const carryGripY = lerp(startGripY, endGripY, frame.carry)
    const targetGantryX = carryGripX - GRIPPER_XY_OFFSET.x
    const targetGantryY = carryGripY - GRIPPER_XY_OFFSET.y

    // Glide from the previous gantry XY onto the pickup labware during initial approach.
    const prevXY = prev.gantryXY
    const approachBlend = easeInOutCubic(clamp01(linearT / 0.12))
    const gantryX =
      prevXY != null
        ? lerp(prevXY.x, targetGantryX, approachBlend)
        : targetGantryX
    const gantryY =
      prevXY != null
        ? lerp(prevXY.y, targetGantryY, approachBlend)
        : targetGantryY

    const gripTopZ =
      lerp(startOrigin.z, nextLabware.origin.z, frame.carry) +
      footprint.topCenterOffset.z +
      frame.lift * LABWARE_LIFT_MM
    // Place the bottom of the 18 mm tall paddles around the upper wall of the plate.
    const gripPaddleZ = Math.max(2, gripTopZ - Math.min(footprint.size.z, 14))
    const idleZ = Math.max(GRIPPER_IDLE_Z_MM, gripPaddleZ + 30)
    const gripperZ = lerp(gripPaddleZ, idleZ, frame.hover)

    return {
      gantryXY: { x: gantryX, y: gantryY },
      activePipetteId: null,
      activePipettePosition: null,
      gripper: {
        x: gantryX + GRIPPER_XY_OFFSET.x,
        y: gantryY + GRIPPER_XY_OFFSET.y,
        z: gripperZ,
        jawOpen: frame.jawOpen,
        active: true,
        labwareSizeY: footprint.size.y,
      },
    }
  }

  // 2. Active pipette step: the active pipette's 3D path drives the carriage XY.
  const activePipetteId = next.activePipetteId
  if (activePipetteId != null) {
    const pos = getStepPipettePosition(tween, activePipetteId, nowMs)
    if (pos != null) {
      const offset = getMountXYOffset(
        next.pipettes[activePipetteId]?.mount ?? null
      )
      const gantryXY = { x: pos.x - offset.x, y: pos.y - offset.y }
      return {
        gantryXY,
        activePipetteId,
        activePipettePosition: pos,
        gripper: {
          x: gantryXY.x + GRIPPER_XY_OFFSET.x,
          y: gantryXY.y + GRIPPER_XY_OFFSET.y,
          z: GRIPPER_IDLE_Z_MM,
          jawOpen: 1,
          active: false,
          labwareSizeY: 86,
        },
      }
    }
  }

  // 3. Non-motion step: interpolate carriage XY from previous pose to next pose.
  const t = getTweenProgress(tween, nowMs)
  const prevXY = prev.gantryXY ?? next.gantryXY ?? defaultXY
  const nextXY = next.gantryXY ?? prevXY
  const gantryXY = {
    x: lerp(prevXY.x, nextXY.x, t),
    y: lerp(prevXY.y, nextXY.y, t),
  }
  return {
    gantryXY,
    activePipetteId: null,
    activePipettePosition: null,
    gripper: {
      x: gantryXY.x + GRIPPER_XY_OFFSET.x,
      y: gantryXY.y + GRIPPER_XY_OFFSET.y,
      z: GRIPPER_IDLE_Z_MM,
      jawOpen: 1,
      active: false,
      labwareSizeY: 86,
    },
  }
}
