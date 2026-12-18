import { describe, expect, it } from 'vitest'

import {
  DEFAULT_FLOW_RATE_UL_S,
  XY_SPEED_MM_S,
  Z_SPEED_HIGH_THROUGHPUT_MM_S,
  Z_SPEED_LOW_THROUGHPUT_MM_S,
  buildPipettePath,
  getGripperFrame,
  getStepMotion,
  getZSpeedForPipetteName,
  samplePath,
} from '../motion'

import type { MotionCommand } from '../motion'

const cmd = (
  commandType: string,
  params: Record<string, unknown> = {}
): MotionCommand => ({ commandType, params })

describe('getZSpeedForPipetteName', () => {
  it('uses the high-throughput speed for 1000 and 200 uL loads', () => {
    expect(getZSpeedForPipetteName('p1000_single_flex')).toBe(
      Z_SPEED_HIGH_THROUGHPUT_MM_S
    )
    expect(getZSpeedForPipetteName('p200_96')).toBe(
      Z_SPEED_HIGH_THROUGHPUT_MM_S
    )
  })

  it('uses the low-throughput speed otherwise', () => {
    expect(getZSpeedForPipetteName('p300_single_gen3')).toBe(
      Z_SPEED_LOW_THROUGHPUT_MM_S
    )
    expect(getZSpeedForPipetteName(null)).toBe(Z_SPEED_LOW_THROUGHPUT_MM_S)
  })
})

describe('buildPipettePath', () => {
  it('is a single vertical segment when the XY move is negligible', () => {
    const path = buildPipettePath(
      { x: 10, y: 10, z: 100 },
      { x: 10, y: 10, z: 20 },
      Z_SPEED_LOW_THROUGHPUT_MM_S
    )
    expect(path).toHaveLength(1)
    expect(path[0].durationMs).toBeCloseTo(
      (80 / Z_SPEED_LOW_THROUGHPUT_MM_S) * 1000
    )
  })

  it('is empty when nothing moves', () => {
    expect(
      buildPipettePath({ x: 1, y: 2, z: 3 }, { x: 1, y: 2, z: 3 }, 100)
    ).toEqual([])
  })

  it('arcs over the higher of the two points: retract, travel, descend', () => {
    const start = { x: 0, y: 0, z: 50 }
    const end = { x: 200, y: 0, z: 30 }
    const path = buildPipettePath(start, end, Z_SPEED_LOW_THROUGHPUT_MM_S)
    expect(path).toHaveLength(3)
    const safeZ = path[0].end.z
    expect(safeZ).toBeGreaterThan(Math.max(start.z, end.z))
    expect(path[1].start.z).toBe(safeZ)
    expect(path[1].end.z).toBe(safeZ)
    expect(path[2].end).toEqual(end)
    // The travel leg runs at the XY speed over the full distance.
    expect(path[1].durationMs).toBeCloseTo((200 / XY_SPEED_MM_S) * 1000)
  })
})

describe('getStepMotion', () => {
  it('plays a move along a path with a bounded duration', () => {
    const motion = getStepMotion({
      command: cmd('moveToWell', { pipetteId: 'p1' }),
      start: { x: 0, y: 0, z: 100 },
      end: { x: 100, y: 0, z: 10 },
      zSpeedMmS: Z_SPEED_LOW_THROUGHPUT_MM_S,
    })
    expect(motion.op).toEqual({ kind: 'move' })
    expect(motion.path.length).toBeGreaterThan(0)
    expect(motion.durationMs).toBeGreaterThanOrEqual(150)
    expect(motion.durationMs).toBeLessThanOrEqual(4000)
  })

  it('paces aspirate by volume over the default flow rate', () => {
    const motion = getStepMotion({
      command: cmd('aspirate', {
        pipetteId: 'p1',
        labwareId: 'lw',
        wellName: 'A1',
        volume: 300,
      }),
      start: null,
      end: null,
      zSpeedMmS: 100,
    })
    expect(motion.op).toMatchObject({
      kind: 'liquid',
      action: 'aspirate',
      labwareId: 'lw',
      wellName: 'A1',
    })
    expect(motion.durationMs).toBeCloseTo((300 / DEFAULT_FLOW_RATE_UL_S) * 1000)
  })

  it('keeps tiny liquid transfers visible with a floor', () => {
    const motion = getStepMotion({
      command: cmd('dispense', { pipetteId: 'p1', volume: 1 }),
      start: null,
      end: null,
      zSpeedMmS: 100,
    })
    expect(motion.durationMs).toBe(250)
  })

  it('scales mix with repetitions', () => {
    const motion = getStepMotion({
      command: cmd('mix', { pipetteId: 'p1', volume: 100, repetitions: 3 }),
      start: null,
      end: null,
      zSpeedMmS: 100,
    })
    expect(motion.op).toMatchObject({
      kind: 'liquid',
      action: 'mix',
      repetitions: 3,
    })
    // 3 repetitions, 2 strokes each, 100 uL at 300 uL/s.
    expect(motion.durationMs).toBeCloseTo(
      3 * 2 * (100 / DEFAULT_FLOW_RATE_UL_S) * 1000
    )
  })

  it('runs a gripper move for moveLabware', () => {
    const motion = getStepMotion({
      command: cmd('moveLabware', { labwareId: 'plate' }),
      start: null,
      end: null,
      zSpeedMmS: 100,
    })
    expect(motion.op).toEqual({ kind: 'gripper', labwareId: 'plate' })
    expect(motion.path).toEqual([])
  })
})

describe('samplePath', () => {
  const path = [
    {
      start: { x: 0, y: 0, z: 0 },
      end: { x: 10, y: 0, z: 0 },
      durationMs: 1000,
    },
  ]

  it('returns null without a path', () => {
    expect(samplePath([], 100)).toBeNull()
  })

  it('starts at the first point and ends at the last', () => {
    expect(samplePath(path, 0)).toEqual({ x: 0, y: 0, z: 0 })
    expect(samplePath(path, 5000)).toEqual({ x: 10, y: 0, z: 0 })
  })

  it('eases through the middle of a segment', () => {
    const middle = samplePath(path, 500)
    expect(middle?.x).toBeCloseTo(5)
  })
})

describe('getGripperFrame', () => {
  it('starts with the head at the gantry and jaws open', () => {
    expect(getGripperFrame(0)).toEqual({
      hover: 1,
      jawOpen: 1,
      lift: 0,
      carry: 0,
    })
  })

  it('closes the jaws before the labware lifts', () => {
    const closing = getGripperFrame(0.25)
    expect(closing.jawOpen).toBeLessThan(1)
    expect(closing.lift).toBe(0)
  })

  it('carries the labware only while it is lifted', () => {
    const carrying = getGripperFrame(0.55)
    expect(carrying.lift).toBe(1)
    expect(carrying.carry).toBeGreaterThan(0)
    expect(carrying.carry).toBeLessThan(1)
    expect(getGripperFrame(0.5).jawOpen).toBe(0)
  })

  it('ends with the labware placed, jaws open, and the head retreated', () => {
    expect(getGripperFrame(1)).toEqual({
      hover: 1,
      jawOpen: 1,
      lift: 0,
      carry: 1,
    })
  })

  it('clamps progress outside [0, 1]', () => {
    expect(getGripperFrame(-1)).toEqual(getGripperFrame(0))
    expect(getGripperFrame(2)).toEqual(getGripperFrame(1))
  })
})
