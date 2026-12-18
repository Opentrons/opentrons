import { describe, expect, it } from 'vitest'

import {
  GRIPPER_XY_OFFSET,
  RIGHT_MOUNT_XY_OFFSET,
  getMountXYOffset,
} from '../../geometry/gantry'
import { EMPTY_POSE } from '../../geometry/types'
import { GRIPPER_IDLE_Z_MM } from '../sceneStyle'
import { getActionProgress, getStepGantryState } from '../tween'

import type { ScenePose } from '../../geometry/types'
import type { SceneTween } from '../tween'

const makeTween = (overrides: Partial<SceneTween>): SceneTween => ({
  prev: EMPTY_POSE,
  next: EMPTY_POSE,
  motion: { durationMs: 0, path: [], op: { kind: 'none' } },
  startedAt: 0,
  durationMs: 0,
  footprints: {},
  deckCenter: { x: 200, y: 200, z: 0 },
  ...overrides,
})

describe('getStepGantryState', () => {
  it('moves the gantry carriage, other pipette mount, and gripper together when the right pipette moves', () => {
    const next: ScenePose = {
      ...EMPTY_POSE,
      activePipetteId: 'rightPip',
      gantryXY: { x: 100, y: 150 },
      pipettes: {
        leftPip: {
          mount: 'left',
          hasTip: false,
          position: { x: 10, y: 20, z: 200 },
          volumePerTipUl: 0,
          liquidColor: null,
        },
        rightPip: {
          mount: 'right',
          hasTip: true,
          position: {
            x: 100 + RIGHT_MOUNT_XY_OFFSET.x,
            y: 150,
            z: 50,
          },
          volumePerTipUl: 0,
          liquidColor: null,
        },
      },
    }
    const state = getStepGantryState(makeTween({ next }), 1000)
    expect(state.gantryXY).toEqual({ x: 100, y: 150 })
    expect(state.activePipetteId).toBe('rightPip')
    expect(state.activePipettePosition).toEqual({
      x: 100 + RIGHT_MOUNT_XY_OFFSET.x,
      y: 150,
      z: 50,
    })
    // Left pipette sits at gantryXY + left mount offset (never left behind at x=10, y=20)
    const leftOffset = getMountXYOffset('left')
    expect(state.gantryXY.x + leftOffset.x).toBe(100)
    expect(state.gantryXY.y + leftOffset.y).toBe(150)
    // Gripper rides on the same carriage at its idle Z
    expect(state.gripper.x).toBeCloseTo(100 + GRIPPER_XY_OFFSET.x)
    expect(state.gripper.y).toBeCloseTo(150 + GRIPPER_XY_OFFSET.y)
    expect(state.gripper.z).toBe(GRIPPER_IDLE_Z_MM)
    expect(state.gripper.active).toBe(false)
  })

  it('drives the gantry carriage from the gripper during moveLabware', () => {
    const next: ScenePose = {
      ...EMPTY_POSE,
      gripperLabwareId: 'plate1',
      labware: {
        plate1: {
          origin: { x: 200, y: 100, z: 0 },
          slotId: 'C2',
          moduleId: null,
          wells: {},
          tipPresent: null,
        },
      },
    }
    const state = getStepGantryState(
      makeTween({
        prev: next,
        next,
        durationMs: 1000,
        footprints: {
          plate1: {
            topCenterOffset: { x: 64, y: 43, z: 15 },
            size: { x: 128, y: 86, z: 15 },
          },
        },
      }),
      500
    )
    expect(state.gripper.active).toBe(true)
    expect(state.gripper.x).toBeCloseTo(264)
    expect(state.gripper.y).toBeCloseTo(143)
    expect(state.gantryXY.x).toBeCloseTo(264 - GRIPPER_XY_OFFSET.x)
    expect(state.gantryXY.y).toBeCloseTo(143 - GRIPPER_XY_OFFSET.y)
  })
})

describe('getActionProgress', () => {
  it('stays at 0 during arc travel and eases 0->1 only after arrival', () => {
    const tween = makeTween({
      motion: {
        durationMs: 1000,
        path: [
          {
            start: { x: 0, y: 0, z: 10 },
            end: { x: 0, y: 0, z: 50 },
            durationMs: 200,
          },
          {
            start: { x: 0, y: 0, z: 50 },
            end: { x: 100, y: 0, z: 50 },
            durationMs: 200,
          },
          {
            start: { x: 100, y: 0, z: 50 },
            end: { x: 100, y: 0, z: 10 },
            durationMs: 200,
          },
        ],
        op: { kind: 'none' },
      },
      startedAt: 0,
      durationMs: 500, // 2x playback speed
    })
    // 60% of step (300ms at 2x speed) is travel; liquid must stay at 0 throughout.
    expect(getActionProgress(tween, 0)).toBe(0)
    expect(getActionProgress(tween, 150)).toBe(0)
    expect(getActionProgress(tween, 300)).toBe(0)
    // Halfway through the remaining 40% (at 400ms), action is at 0.5.
    expect(getActionProgress(tween, 400)).toBeCloseTo(0.5)
    expect(getActionProgress(tween, 500)).toBe(1)
  })
})
