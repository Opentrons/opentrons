import { describe, expect, it } from 'vitest'

import {
  ALL,
  COLUMN,
  PARTIAL_COLUMN,
  ROW,
  SINGLE,
} from '@opentrons/shared-data'

import {
  NOZZLE_PITCH_MM,
  getActiveNozzleOffsets,
  getHeadCenterOffsetFromPrimary,
} from '../nozzles'

describe('getActiveNozzleOffsets', () => {
  it('returns 1 nozzle at origin for a single-channel pipette', () => {
    expect(getActiveNozzleOffsets(1)).toEqual([{ x: 0, y: 0 }])
  })

  it('places A1 at (0, 0) and H1 at (0, -63) for an 8-channel pipette', () => {
    const offsets = getActiveNozzleOffsets(8)
    expect(offsets).toHaveLength(8)
    expect(offsets[0]).toEqual({ x: 0, y: 0 })
    expect(offsets[7]).toEqual({ x: 0, y: -7 * NOZZLE_PITCH_MM })
  })

  it('supports SINGLE and PARTIAL_COLUMN on an 8-channel pipette', () => {
    expect(getActiveNozzleOffsets(8, SINGLE, 'H1')).toEqual([{ x: 0, y: 0 }])
    const partial = getActiveNozzleOffsets(8, PARTIAL_COLUMN, 'F1')
    expect(partial).toHaveLength(3)
    expect(partial[0]).toEqual({ x: 0, y: 0 })
    expect(partial[2]).toEqual({ x: 0, y: -2 * NOZZLE_PITCH_MM })
    expect(getActiveNozzleOffsets(8, ALL)).toHaveLength(8)
  })

  it('defaults to all 96 nozzles anchored at A1=(0,0) and supports partial layouts', () => {
    const all = getActiveNozzleOffsets(96)
    expect(all).toHaveLength(96)
    expect(all[0]).toEqual({ x: 0, y: 0 })
    expect(getActiveNozzleOffsets(96, COLUMN, 'A1')).toHaveLength(8)
    expect(getActiveNozzleOffsets(96, ROW, 'A1')).toHaveLength(12)
    expect(getActiveNozzleOffsets(96, SINGLE, 'A1')).toEqual([{ x: 0, y: 0 }])
  })
})

describe('getHeadCenterOffsetFromPrimary', () => {
  it('shifts an 8-channel head center -31.5 mm in Y relative to A1', () => {
    expect(getHeadCenterOffsetFromPrimary(8)).toEqual({ x: 0, y: -31.5 })
    expect(getHeadCenterOffsetFromPrimary(8, SINGLE, 'H1')).toEqual({
      x: 0,
      y: 31.5,
    })
  })

  it('shifts a 96-channel head center (+49.5, -31.5) relative to A1', () => {
    expect(getHeadCenterOffsetFromPrimary(96)).toEqual({ x: 49.5, y: -31.5 })
  })
})
