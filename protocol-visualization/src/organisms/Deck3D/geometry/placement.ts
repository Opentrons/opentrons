import {
  FLEX_STACKER_MODULE_TYPE,
  computeLabwareOrigin,
  getAddressableAreaFromSlotId,
  getModuleDef,
  getPositionFromSlotId,
  getSchema2Dimensions,
} from '@opentrons/shared-data'
import { HOPPER_STACKER_LOCATION } from '@opentrons/step-generation'

import type {
  DeckDefinition,
  LabwareDefinition,
  ModuleDefinition,
} from '@opentrons/shared-data'
import type {
  FlexStackerModuleState,
  InvariantContext,
  TimelineFrame,
} from '@opentrons/step-generation'
import type { Vec3 } from './types'

/** Flex standard slot footprint, used if the deck has no bounding box for a slot. */
const FALLBACK_SLOT_X_MM = 128
const FALLBACK_SLOT_Y_MM = 86

/** Horizontal distance (+X) from column 4 shuttle pickup to the external Flex Stacker hopper cavity. */
export const STACKER_HOPPER_OFFSET_X_MM = 178
/** Height (deck Z, in mm) of the bottom shelf of the external Flex Stacker hopper tower. */
export const STACKER_HOPPER_BASE_Z_MM = 155

export interface LabwarePlacement {
  origin: Vec3
  slotId: string
  moduleId: string | null
}

/**
 * Offset from a labware's origin to its front-left-bottom corner. Schema 2
 * labware has its origin at the front-left-bottom, so this is zero. Schema 3
 * labware can put its origin elsewhere, so the offset comes from its slot
 * footprint feature. Mirrors the logic in shared-data positionMath.
 */
export function getLabwareFrontLeftBottomOffset(
  definition: LabwareDefinition
): Vec3 {
  if (definition.schemaVersion === 2) return { x: 0, y: 0, z: 0 }
  const footprint = definition.features.slotFootprintAsChild
  return {
    x: footprint?.backLeft.x ?? 0,
    y: footprint?.frontRight.y ?? 0,
    z: footprint?.z ?? 0,
  }
}

export function getLabwareDimensionsMm(definition: LabwareDefinition): {
  x: number
  y: number
  z: number
} {
  const dims = getSchema2Dimensions(definition)
  return { x: dims.xDimension, y: dims.yDimension, z: dims.zDimension }
}

/**
 * Deck-space placement for a labware in the given timeline frame. Returns null
 * when the labware is off deck or its location cannot be resolved.
 */
export function getLabwarePlacement(args: {
  labwareId: string
  frame: TimelineFrame
  invariantContext: InvariantContext
  deckDefinition: DeckDefinition
}): LabwarePlacement | null {
  const { labwareId, frame, invariantContext, deckDefinition } = args
  const labwareState = frame.labware[labwareId]
  if (labwareState == null) return null

  const stack = labwareState.stack
  const slotId = stack[stack.length - 1]
  if (slotId == null || slotId === 'offDeck') return null

  const labwareIdsTopToBottom = stack.filter(
    id => invariantContext.labwareEntities[id] != null
  )
  const definitions = labwareIdsTopToBottom.map(
    id => invariantContext.labwareEntities[id].def
  )
  if (definitions.length === 0) return null

  const moduleId = stack.find(id => frame.modules[id] != null) ?? null
  const moduleEntry = moduleId != null ? frame.modules[moduleId] : null

  // Labware stored in a Flex Stacker's external hopper stacks vertically inside
  // the hopper tower outside the right side of the Flex frame.
  if (
    moduleId != null &&
    moduleEntry != null &&
    stack.includes(HOPPER_STACKER_LOCATION) &&
    moduleEntry.moduleState.type === FLEX_STACKER_MODULE_TYPE
  ) {
    const slotPos = getPositionFromSlotId(slotId, deckDefinition)
    if (slotPos == null) return null
    const stackerState = moduleEntry.moduleState as FlexStackerModuleState
    const hopperGroups = stackerState.labwareInHopper ?? []
    let zOffset = 0
    for (const group of hopperGroups) {
      const orderedIds = [
        group.adapterLabwareId,
        group.primaryLabwareId,
        group.lidLabwareId,
      ].filter((id): id is string => id != null)
      const idxInGroup = orderedIds.indexOf(labwareId)
      if (idxInGroup >= 0) {
        for (let i = 0; i < idxInGroup; i++) {
          const pieceDef = invariantContext.labwareEntities[orderedIds[i]]?.def
          if (pieceDef != null) {
            zOffset += getLabwareDimensionsMm(pieceDef).z
          }
        }
        return {
          origin: {
            x: slotPos[0] + STACKER_HOPPER_OFFSET_X_MM,
            y: slotPos[1],
            z: STACKER_HOPPER_BASE_Z_MM + zOffset,
          },
          slotId,
          moduleId,
        }
      }
      // Add full height of this stored group below ours.
      for (const pieceId of orderedIds) {
        const pieceDef = invariantContext.labwareEntities[pieceId]?.def
        if (pieceDef != null) {
          zOffset += getLabwareDimensionsMm(pieceDef).z
        }
      }
    }
    return {
      origin: {
        x: slotPos[0] + STACKER_HOPPER_OFFSET_X_MM,
        y: slotPos[1],
        z: STACKER_HOPPER_BASE_Z_MM + zOffset,
      },
      slotId,
      moduleId,
    }
  }

  const moduleModel =
    moduleId != null ? invariantContext.moduleEntities[moduleId]?.model : null
  const moduleDefinition: ModuleDefinition | null =
    moduleModel != null ? getModuleDef(moduleModel) : null

  const origin = computeLabwareOrigin({
    labwareDefinitionsTopToBottom: definitions,
    moduleDefinition,
    slotId,
    deckDefinition,
  })
  if (origin == null) return null

  return { origin, slotId, moduleId }
}

/**
 * Apply a 4x4 affine transform matrix (row-major) from module `slotTransforms`
 * to a 3D offset vector.
 */
function applyAffineTransform(matrix: number[][], offset: Vec3): Vec3 {
  return {
    x:
      matrix[0][0] * offset.x +
      matrix[0][1] * offset.y +
      matrix[0][2] * offset.z +
      matrix[0][3],
    y:
      matrix[1][0] * offset.x +
      matrix[1][1] * offset.y +
      matrix[1][2] * offset.z +
      matrix[1][3],
    z:
      matrix[2][0] * offset.x +
      matrix[2][1] * offset.y +
      matrix[2][2] * offset.z +
      matrix[2][3],
  }
}

/**
 * Front-left-bottom corner of a module, based on the slot it occupies and any
 * deck-specific slot transform (e.g. Flex recessed module caddies).
 */
export function getModuleFrontLeftBottom(
  slotId: string,
  moduleDefinition: ModuleDefinition,
  deckDefinition: DeckDefinition
): Vec3 | null {
  const slot = getPositionFromSlotId(slotId, deckDefinition)
  if (slot == null) return null
  const baseCorner = moduleDefinition.cornerOffsetFromSlot ?? {
    x: 0,
    y: 0,
    z: 0,
  }
  const slotTransforms =
    moduleDefinition.slotTransforms[deckDefinition.otId]?.[slotId]
  const transform =
    slotTransforms?.cornerOffsetFromSlot ?? slotTransforms?.labwareOffset
  const corner =
    transform != null ? applyAffineTransform(transform, baseCorner) : baseCorner
  return {
    x: slot[0] + corner.x,
    y: slot[1] + corner.y,
    z: (slot[2] ?? 0) + corner.z,
  }
}

/**
 * Height of the surface a labware sits on. For most modules this is the
 * labware offset's z, which is where the labware origin lands.
 */
export function getModuleTopHeightMm(
  moduleDefinition: ModuleDefinition
): number {
  const labwareOffsetZ = moduleDefinition.labwareOffset.z
  return labwareOffsetZ > 0
    ? labwareOffsetZ
    : moduleDefinition.dimensions.bareOverallHeight
}

/** Bottom-center of a well and its top rim, in labware-origin-relative deck mm. */
export function getWellPoints(
  origin: Vec3,
  definition: LabwareDefinition,
  wellName: string
): { bottom: Vec3; top: Vec3; depth: number } | null {
  const well = definition.wells[wellName]
  if (well == null) return null
  const bottom = {
    x: origin.x + well.x,
    y: origin.y + well.y,
    z: origin.z + well.z,
  }
  return {
    bottom,
    top: { x: bottom.x, y: bottom.y, z: bottom.z + well.depth },
    depth: well.depth,
  }
}

/** Center of a deck slot at deck height 0. Null if the slot is not on the deck. */
export function getSlotCenter(
  slotId: string,
  deckDefinition: DeckDefinition
): Vec3 | null {
  const origin = getPositionFromSlotId(slotId, deckDefinition)
  if (origin == null) return null
  const area = getAddressableAreaFromSlotId(slotId, deckDefinition)
  const xDim = area?.boundingBox.xDimension ?? FALLBACK_SLOT_X_MM
  const yDim = area?.boundingBox.yDimension ?? FALLBACK_SLOT_Y_MM
  return {
    x: origin[0] + xDim / 2,
    y: origin[1] + yDim / 2,
    z: origin[2] ?? 0,
  }
}

/**
 * Deck-space footprint of a slot, from its origin to its far corner. Null when
 * the slot is not on this deck.
 */
export function getSlotFootprint(
  slotId: string,
  deckDefinition: DeckDefinition
): { min: Vec3; max: Vec3 } | null {
  const origin = getPositionFromSlotId(slotId, deckDefinition)
  if (origin == null) return null
  const area = getAddressableAreaFromSlotId(slotId, deckDefinition)
  const xDim = area?.boundingBox.xDimension ?? FALLBACK_SLOT_X_MM
  const yDim = area?.boundingBox.yDimension ?? FALLBACK_SLOT_Y_MM
  const z = origin[2] ?? 0
  return {
    min: { x: origin[0], y: origin[1], z },
    max: { x: origin[0] + xDim, y: origin[1] + yDim, z },
  }
}
