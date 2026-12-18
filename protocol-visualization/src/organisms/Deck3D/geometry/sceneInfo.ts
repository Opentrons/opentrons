import {
  FLEX_ROBOT_TYPE,
  getDeckDefFromRobotType,
} from '@opentrons/shared-data'

import { getScenePose, getStepMotionFromPoses } from './pose'
import { getWellLiquidHeightMm } from './wellLiquid'

import type { Liquid, RunTimeCommand } from '@opentrons/shared-data'
import type { InvariantContext } from '@opentrons/step-generation'
import type { Vec3 } from './types'

/**
 * Numbers for the step detail card, computed from the same pose and motion
 * that drive the 3D scene. Null fields mean the step does not have that value.
 */
export interface StepSceneInfo {
  /** Mount of the pipette this step uses. Null for steps with no pipette. */
  mount: 'left' | 'right' | null
  /** Critical point (tip end, or nozzle) in deck mm. */
  gantry: Vec3 | null
  hasTip: boolean
  /** Height of the critical point above the target well's bottom. */
  heightAboveWellBottomMm: number | null
  /** Depth of the tip below the liquid surface. Negative when it is above the surface. */
  immersionDepthMm: number | null
  /** Liquid height in the target well at this step. */
  liquidHeightMm: number | null
  /** Horizontal distance from the previous critical point to this one. */
  travelDistanceMm: number
  /** Estimated real-time duration of the step's motion. */
  estimatedMoveMs: number
}

function readString(
  params: Record<string, unknown> | undefined,
  key: string
): string | null {
  const value = params?.[key]
  return typeof value === 'string' ? value : null
}

/**
 * Scene numbers for the step at `index`. Computed from the commands up to that
 * step, so it matches what the 3D view shows.
 */
export function computeStepSceneInfo(args: {
  commands: RunTimeCommand[]
  index: number
  invariantContext: InvariantContext
  liquids: Liquid[]
}): StepSceneInfo | null {
  const { commands, index, invariantContext, liquids } = args
  const command = commands[index]
  if (command == null) return null

  const deckDefinition = getDeckDefFromRobotType(FLEX_ROBOT_TYPE)
  const pose = getScenePose({
    commands,
    index,
    invariantContext,
    deckDefinition,
    liquids,
  })
  const previousPose = getScenePose({
    commands,
    index: index - 1,
    invariantContext,
    deckDefinition,
    liquids,
  })

  const pipetteId = readString(
    command.params as Record<string, unknown>,
    'pipetteId'
  )
  const pipette = pipetteId != null ? pose.pipettes[pipetteId] : undefined
  const gantry = pipette?.position ?? null
  const previous =
    pipetteId != null
      ? (previousPose.pipettes[pipetteId]?.position ?? null)
      : null

  const travelDistanceMm =
    gantry != null && previous != null
      ? Math.hypot(gantry.x - previous.x, gantry.y - previous.y)
      : 0

  const motion = getStepMotionFromPoses({
    commands,
    index,
    previousPose,
    nextPose: pose,
    invariantContext,
  })

  // Target well, for the step's height and liquid readouts.
  const labwareId = readString(
    command.params as Record<string, unknown>,
    'labwareId'
  )
  const wellName = readString(
    command.params as Record<string, unknown>,
    'wellName'
  )
  const labwareVisual = labwareId != null ? pose.labware[labwareId] : undefined
  const entity =
    labwareId != null ? invariantContext.labwareEntities[labwareId] : undefined
  const well = wellName != null ? entity?.def.wells[wellName] : undefined

  let heightAboveWellBottomMm: number | null = null
  let immersionDepthMm: number | null = null
  let liquidHeight: number | null = null
  if (
    gantry != null &&
    labwareVisual != null &&
    entity != null &&
    well != null &&
    wellName != null
  ) {
    const bottomZ = labwareVisual.origin.z + well.z
    heightAboveWellBottomMm = gantry.z - bottomZ
    const volume = labwareVisual.wells[wellName]?.volumeUl ?? 0
    liquidHeight = getWellLiquidHeightMm(volume, entity.def, wellName)
    const surfaceZ = bottomZ + liquidHeight
    immersionDepthMm = liquidHeight > 0 ? surfaceZ - gantry.z : null
  }

  return {
    mount: pipette?.mount ?? null,
    gantry,
    hasTip: pipette?.hasTip ?? false,
    heightAboveWellBottomMm,
    immersionDepthMm,
    liquidHeightMm: liquidHeight,
    travelDistanceMm,
    estimatedMoveMs: motion.durationMs,
  }
}
