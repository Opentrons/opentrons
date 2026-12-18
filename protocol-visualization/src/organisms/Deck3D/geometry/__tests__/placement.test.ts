import { describe, expect, it } from 'vitest'

import {
  FLEX_ROBOT_TYPE,
  HEATERSHAKER_MODULE_V1,
  MAGNETIC_BLOCK_V1,
  TEMPERATURE_MODULE_V2,
  THERMOCYCLER_MODULE_V2,
  getDeckDefFromRobotType,
  getModuleDef,
} from '@opentrons/shared-data'

import {
  getLabwareFrontLeftBottomOffset,
  getModuleFrontLeftBottom,
  getModuleTopHeightMm,
  getSlotCenter,
  getWellPoints,
} from '../placement'

import type { LabwareDefinition } from '@opentrons/shared-data'

/** Minimal schema 2 labware with one circular well, enough for well geometry. */
const labwareDef = {
  schemaVersion: 2,
  wells: {
    A1: {
      shape: 'circular',
      diameter: 6,
      depth: 10,
      x: 9,
      y: 20,
      z: 2,
    },
  },
} as unknown as LabwareDefinition

describe('getWellPoints', () => {
  it('places the well bottom at labware origin plus well offset', () => {
    const points = getWellPoints({ x: 100, y: 50, z: 5 }, labwareDef, 'A1')
    expect(points).not.toBeNull()
    expect(points?.bottom).toEqual({ x: 109, y: 70, z: 7 })
  })

  it('places the rim at bottom plus well depth', () => {
    const points = getWellPoints({ x: 0, y: 0, z: 0 }, labwareDef, 'A1')
    expect(points?.top).toEqual({ x: 9, y: 20, z: 12 })
    expect(points?.depth).toBe(10)
  })

  it('returns null for unknown well names', () => {
    expect(getWellPoints({ x: 0, y: 0, z: 0 }, labwareDef, 'Z99')).toBeNull()
  })
})

describe('getLabwareFrontLeftBottomOffset', () => {
  it('is zero for schema 2 labware, whose origin is already front-left-bottom', () => {
    expect(getLabwareFrontLeftBottomOffset(labwareDef)).toEqual({
      x: 0,
      y: 0,
      z: 0,
    })
  })
})

describe('getModuleTopHeightMm', () => {
  it('uses the labware offset height for a thermocycler', () => {
    const def = getModuleDef(THERMOCYCLER_MODULE_V2)
    expect(getModuleTopHeightMm(def)).toBe(def.labwareOffset.z)
    expect(getModuleTopHeightMm(def)).toBeGreaterThan(0)
  })
})

describe('getModuleFrontLeftBottom', () => {
  const deck = getDeckDefFromRobotType(FLEX_ROBOT_TYPE)

  it('recesses Flex caddy modules below deck z=0 via slotTransforms', () => {
    const hs = getModuleFrontLeftBottom(
      'C1',
      getModuleDef(HEATERSHAKER_MODULE_V1),
      deck
    )
    const temp = getModuleFrontLeftBottom(
      'D1',
      getModuleDef(TEMPERATURE_MODULE_V2),
      deck
    )
    const tc = getModuleFrontLeftBottom(
      'B1',
      getModuleDef(THERMOCYCLER_MODULE_V2),
      deck
    )
    expect(hs?.z).toBeCloseTo(-49.325)
    expect(temp?.z).toBeCloseTo(-71.09)
    expect(tc?.z).toBeCloseTo(-98)
  })

  it('keeps non-recessed Flex modules (like Magnetic Block) at deck z=0', () => {
    const mag = getModuleFrontLeftBottom(
      'A3',
      getModuleDef(MAGNETIC_BLOCK_V1),
      deck
    )
    expect(mag?.z).toBe(0)
  })
})

describe('getSlotCenter', () => {
  const deck = getDeckDefFromRobotType(FLEX_ROBOT_TYPE)

  it('returns a point in the middle of a standard slot at deck height 0', () => {
    const center = getSlotCenter('D1', deck)
    expect(center).not.toBeNull()
    expect(center?.z).toBe(0)
  })

  it('returns null for slots that are not on the deck', () => {
    expect(getSlotCenter('NOT_A_SLOT', deck)).toBeNull()
  })

  it('places slots in the same row at increasing x, and different rows at different y', () => {
    const d1 = getSlotCenter('D1', deck)
    const d2 = getSlotCenter('D2', deck)
    const a1 = getSlotCenter('A1', deck)
    expect(d1).not.toBeNull()
    expect(d2).not.toBeNull()
    expect(a1).not.toBeNull()
    expect(d2?.x ?? 0).toBeGreaterThan(d1?.x ?? 0)
    expect(d2?.y).toBeCloseTo(d1?.y ?? 0)
    expect(a1?.y).not.toBeCloseTo(d1?.y ?? 0)
  })
})
