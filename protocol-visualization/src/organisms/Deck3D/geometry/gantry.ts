/**
 * Flex XY gantry carriage mount offsets, in deck millimetres, relative to the
 * left mount. Derived from `defaults_ot3.py` and `FLEX PIPETTE AND GRIPPER XY
 * BOUNDS.PDF`:
 * - Right mount sits 54 mm to the right (+x) of the left mount.
 * - Gripper jaw centre sits 125.55 mm to the right (+x) and 4.6 mm forward (-y)
 *   of the left mount.
 *
 * All instruments on the Flex are physically bolted to the same X-carriage on
 * the single Y-rail, so they always translate together in XY.
 */
export interface XYOffset {
  x: number
  y: number
}

export const LEFT_MOUNT_XY_OFFSET: XYOffset = { x: 0, y: 0 }
export const RIGHT_MOUNT_XY_OFFSET: XYOffset = { x: 54, y: 0 }
export const GRIPPER_XY_OFFSET: XYOffset = { x: 125.55, y: -4.6 }

/** XY offset of a pipette mount relative to the gantry carriage (left mount). */
export function getMountXYOffset(mount: 'left' | 'right' | null): XYOffset {
  return mount === 'right' ? RIGHT_MOUNT_XY_OFFSET : LEFT_MOUNT_XY_OFFSET
}
