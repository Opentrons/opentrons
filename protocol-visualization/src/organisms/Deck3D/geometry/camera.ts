import { Matrix4, Vector3 } from 'three'

import { deckToScene } from './math'

import type { Vec3 } from './types'

export type CameraPreset = 'top' | 'iso' | 'front' | 'left' | 'right'

/**
 * Direction from the orbit target to the camera for each preset, in scene
 * space (y up, +z toward the front of the robot). Normalized on use.
 */
export const PRESET_DIRECTIONS: Record<CameraPreset, Vector3> = {
  top: new Vector3(0, 1, 0.001).normalize(),
  front: new Vector3(0, 0.5, 0.87).normalize(),
  iso: new Vector3(0.5, 0.7, 0.5).normalize(),
  left: new Vector3(-0.87, 0.5, 0).normalize(),
  right: new Vector3(0.87, 0.5, 0).normalize(),
}

/** Presets shown in the toolbar, in display order. */
export const CAMERA_TOOLBAR_PRESETS: CameraPreset[] = [
  'top',
  'iso',
  'front',
  'left',
  'right',
]

/** Height of the tallest scene object that matters for side and iso framing, in mm. */
export const SIDE_VIEW_HEIGHT_MM = 450

/** Corners of a deck-space box, converted to scene space. */
export function getBoxCornersScene(min: Vec3, max: Vec3): Vector3[] {
  const corners: Vector3[] = []
  for (const x of [min.x, max.x]) {
    for (const y of [min.y, max.y]) {
      for (const z of [min.z, max.z]) {
        corners.push(new Vector3(...deckToScene({ x, y, z })))
      }
    }
  }
  return corners
}

/**
 * Screen-plane right and up axes for a camera looking from `direction` toward
 * the origin. Used to measure how big a box appears in the view.
 */
export function getViewAxes(direction: Vector3): {
  right: Vector3
  up: Vector3
} {
  const eye = direction.clone().normalize()
  const matrix = new Matrix4().lookAt(
    eye,
    new Vector3(0, 0, 0),
    new Vector3(0, 1, 0)
  )
  return {
    right: new Vector3().setFromMatrixColumn(matrix, 0),
    up: new Vector3().setFromMatrixColumn(matrix, 1),
  }
}

export interface ViewExtents {
  width: number
  height: number
}

/** Width and height of a set of points on the screen plane, in mm. */
export function getExtentsOnView(
  points: Vector3[],
  right: Vector3,
  up: Vector3
): ViewExtents {
  let minR = Infinity
  let maxR = -Infinity
  let minU = Infinity
  let maxU = -Infinity
  points.forEach(point => {
    const r = point.dot(right)
    const u = point.dot(up)
    minR = Math.min(minR, r)
    maxR = Math.max(maxR, r)
    minU = Math.min(minU, u)
    maxU = Math.max(maxU, u)
  })
  return { width: maxR - minR, height: maxU - minU }
}

/**
 * Pixels per mm for an orthographic camera so that `extents` fit in the
 * viewport. `margin` is the share of the viewport the content may fill: 1 fits
 * edge to edge, and 0.9 leaves a 10% border. Zero for a degenerate extent or
 * viewport.
 */
export function getFitZoom(
  extents: ViewExtents,
  viewport: { width: number; height: number },
  margin: number
): number {
  if (extents.width <= 0 || extents.height <= 0) return 0
  if (viewport.width <= 0 || viewport.height <= 0) return 0
  return Math.min(
    (viewport.width * margin) / extents.width,
    (viewport.height * margin) / extents.height
  )
}
