import { Vector3 } from 'three'
import { describe, expect, it } from 'vitest'

import {
  CAMERA_TOOLBAR_PRESETS,
  PRESET_DIRECTIONS,
  getBoxCornersScene,
  getExtentsOnView,
  getFitZoom,
  getViewAxes,
} from '../camera'

describe('camera presets', () => {
  it('uses unit directions for every preset', () => {
    Object.values(PRESET_DIRECTIONS).forEach(direction => {
      expect(direction.length()).toBeCloseTo(1)
    })
  })

  it('looks straight down for top and from the side for left and right', () => {
    expect(PRESET_DIRECTIONS.top.y).toBeCloseTo(1)
    expect(PRESET_DIRECTIONS.left.x).toBeLessThan(0)
    expect(PRESET_DIRECTIONS.right.x).toBeGreaterThan(0)
  })

  it('offers the toolbar presets in order, starting from top', () => {
    expect(CAMERA_TOOLBAR_PRESETS).toEqual([
      'top',
      'iso',
      'front',
      'left',
      'right',
    ])
  })
})

describe('getViewAxes', () => {
  it('returns perpendicular unit axes on the screen plane', () => {
    const { right, up } = getViewAxes(PRESET_DIRECTIONS.iso)
    expect(right.length()).toBeCloseTo(1)
    expect(up.length()).toBeCloseTo(1)
    expect(right.dot(up)).toBeCloseTo(0)
    expect(right.dot(PRESET_DIRECTIONS.iso)).toBeCloseTo(0)
  })
})

describe('getExtentsOnView', () => {
  it('measures the screen-space width and height of points', () => {
    const points = [
      new Vector3(0, 0, 0),
      new Vector3(100, 0, 0),
      new Vector3(0, 40, 0),
    ]
    expect(
      getExtentsOnView(points, new Vector3(1, 0, 0), new Vector3(0, 1, 0))
    ).toEqual({ width: 100, height: 40 })
  })
})

describe('getFitZoom', () => {
  it('fits the limiting axis of the viewport', () => {
    // 100 x 50 mm into 200 x 200 px: width gives 2 px/mm, height gives 4 px/mm.
    expect(
      getFitZoom({ width: 100, height: 50 }, { width: 200, height: 200 }, 1)
    ).toBe(2)
  })

  it('leaves a border with a margin below 1', () => {
    // Half the viewport for the content: 100 mm across 100 px is 1 px/mm.
    expect(
      getFitZoom({ width: 100, height: 50 }, { width: 200, height: 200 }, 0.5)
    ).toBe(1)
  })

  it('never lets the content overflow the viewport', () => {
    const extents = { width: 855, height: 581 }
    const viewport = { width: 675, height: 640 }
    const zoom = getFitZoom(extents, viewport, 0.9)
    expect(extents.width * zoom).toBeLessThanOrEqual(viewport.width)
    expect(extents.height * zoom).toBeLessThanOrEqual(viewport.height)
  })

  it('returns zero for an empty extent or viewport', () => {
    expect(
      getFitZoom({ width: 0, height: 50 }, { width: 200, height: 200 }, 1)
    ).toBe(0)
    expect(
      getFitZoom({ width: 100, height: 50 }, { width: 0, height: 200 }, 1)
    ).toBe(0)
  })
})

describe('getBoxCornersScene', () => {
  it('returns eight corners in scene space', () => {
    const corners = getBoxCornersScene(
      { x: 0, y: 0, z: 0 },
      { x: 10, y: 20, z: 30 }
    )
    expect(corners).toHaveLength(8)
    // Deck y maps to -z in the scene, so the back edge has the smallest z.
    const zs = corners.map(corner => corner.z)
    expect(Math.min(...zs)).toBe(-20)
    expect(Math.max(...zs)).toBeCloseTo(0)
  })
})
