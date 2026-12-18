import type { Vec3 } from './types'

/**
 * Converts deck coordinates (x right, y back, z up) into three.js scene
 * coordinates (x right, y up, z toward the front of the robot). This keeps the
 * camera's default "front" view looking at the robot from the front, and keeps
 * the scene right-handed.
 */
export function deckToScene(v: Vec3): [number, number, number] {
  return [v.x, v.z, -v.y]
}

/** Scene-space size for a box whose deck-space extents are dx (x), dy (y), dz (z). */
export function deckBoxToScene(
  dx: number,
  dy: number,
  dz: number
): [number, number, number] {
  return [dx, dz, dy]
}

export function lerp(a: number, b: number, t: number): number {
  return a + (b - a) * t
}

export function lerpVec3(a: Vec3, b: Vec3, t: number): Vec3 {
  return {
    x: lerp(a.x, b.x, t),
    y: lerp(a.y, b.y, t),
    z: lerp(a.z, b.z, t),
  }
}

export function clamp01(n: number): number {
  return Math.min(1, Math.max(0, n))
}

export function easeInOutCubic(t: number): number {
  const c = clamp01(t)
  return c < 0.5 ? 4 * c * c * c : 1 - Math.pow(-2 * c + 2, 3) / 2
}

export function distanceXY(a: Vec3, b: Vec3): number {
  return Math.hypot(b.x - a.x, b.y - a.y)
}

/**
 * Visual-only horizontal jitter for a shaking module, in mm. Frequency is
 * fixed and slow so the motion reads clearly at any RPM. Zero when not shaking.
 */
export function getShakeOffsetMm(rpm: number, nowMs: number): number {
  if (rpm <= 0) return 0
  return 1.5 * Math.sin((nowMs / 1000) * 2 * Math.PI * 6)
}

/**
 * Height of a liquid column in mm for a given volume in uL (1 uL = 1 mm^3).
 * Clamped to the well depth. Returns 0 for empty or unknown geometry.
 */
export function liquidHeightMm(
  volumeUl: number,
  well: {
    shape: 'circular' | 'rectangular'
    depth: number
    diameter?: number
    xDimension?: number
    yDimension?: number
  }
): number {
  if (volumeUl <= 0) return 0
  const area =
    well.shape === 'circular'
      ? Math.PI * Math.pow((well.diameter ?? 0) / 2, 2)
      : (well.xDimension ?? 0) * (well.yDimension ?? 0)
  if (area <= 0) return 0
  return Math.min(well.depth, volumeUl / area)
}
