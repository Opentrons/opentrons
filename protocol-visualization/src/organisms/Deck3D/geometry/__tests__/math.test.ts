import { describe, expect, it } from 'vitest'

import {
  clamp01,
  deckBoxToScene,
  deckToScene,
  distanceXY,
  easeInOutCubic,
  getShakeOffsetMm,
  lerp,
  lerpVec3,
  liquidHeightMm,
} from '../math'

describe('deckToScene', () => {
  it('maps deck z (up) to scene y, and deck y (back) to negative scene z', () => {
    expect(deckToScene({ x: 1, y: 2, z: 3 })).toEqual([1, 3, -2])
  })

  it('keeps the origin at the origin', () => {
    expect(deckToScene({ x: 0, y: 0, z: 0 })).toEqual([0, 0, -0])
  })

  it('maps deck y to the negative scene z direction (front is positive z)', () => {
    const back = deckToScene({ x: 0, y: 100, z: 0 })
    const front = deckToScene({ x: 0, y: 0, z: 0 })
    expect(back[2]).toBeLessThan(front[2])
  })
})

describe('deckBoxToScene', () => {
  it('swaps the y and z extents so boxes match the scene axes', () => {
    expect(deckBoxToScene(10, 20, 30)).toEqual([10, 30, 20])
  })
})

describe('lerp helpers', () => {
  it('interpolates scalars and vectors', () => {
    expect(lerp(0, 10, 0.25)).toBe(2.5)
    expect(lerpVec3({ x: 0, y: 0, z: 0 }, { x: 4, y: 8, z: 12 }, 0.5)).toEqual({
      x: 2,
      y: 4,
      z: 6,
    })
  })

  it('clamps progress to [0, 1]', () => {
    expect(clamp01(-1)).toBe(0)
    expect(clamp01(2)).toBe(1)
    expect(clamp01(0.3)).toBe(0.3)
  })
})

describe('easeInOutCubic', () => {
  it('starts at 0, ends at 1, and is symmetric around 0.5', () => {
    expect(easeInOutCubic(0)).toBe(0)
    expect(easeInOutCubic(1)).toBe(1)
    expect(easeInOutCubic(0.5)).toBeCloseTo(0.5)
    expect(easeInOutCubic(0.25) + easeInOutCubic(0.75)).toBeCloseTo(1)
  })

  it('clamps out-of-range input', () => {
    expect(easeInOutCubic(-5)).toBe(0)
    expect(easeInOutCubic(5)).toBe(1)
  })
})

describe('distanceXY', () => {
  it('ignores the z component', () => {
    expect(
      distanceXY({ x: 0, y: 0, z: 0 }, { x: 3, y: 4, z: 1000 })
    ).toBeCloseTo(5)
  })
})

describe('getShakeOffsetMm', () => {
  it('is zero when the module is not shaking', () => {
    expect(getShakeOffsetMm(0, 123)).toBe(0)
    expect(getShakeOffsetMm(-10, 123)).toBe(0)
  })

  it('stays within the 1.5 mm amplitude while shaking', () => {
    for (let t = 0; t < 2000; t += 37) {
      expect(Math.abs(getShakeOffsetMm(800, t))).toBeLessThanOrEqual(1.5)
    }
  })
})

describe('liquidHeightMm', () => {
  const circularWell = {
    shape: 'circular' as const,
    depth: 10,
    diameter: 10,
  }
  const rectangularWell = {
    shape: 'rectangular' as const,
    depth: 20,
    xDimension: 5,
    yDimension: 4,
  }

  it('is zero for empty or unknown geometry', () => {
    expect(liquidHeightMm(0, circularWell)).toBe(0)
    expect(liquidHeightMm(-5, circularWell)).toBe(0)
    expect(
      liquidHeightMm(50, { shape: 'rectangular', depth: 10, xDimension: 0 })
    ).toBe(0)
  })

  it('computes height as volume over the well cross-section area', () => {
    // 1 uL = 1 mm^3, so a 5 mm radius circle has area 25*pi mm^2.
    const expected = 100 / (Math.PI * 25)
    expect(liquidHeightMm(100, circularWell)).toBeCloseTo(expected)
    // 5 * 4 = 20 mm^2
    expect(liquidHeightMm(40, rectangularWell)).toBeCloseTo(2)
  })

  it('clamps to the well depth when overfilled', () => {
    expect(liquidHeightMm(10_000, rectangularWell)).toBe(20)
  })
})
