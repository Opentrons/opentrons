import {
  ALL,
  COLUMN,
  PARTIAL_COLUMN,
  PARTIAL_NOZZLE_MAP,
  ROW,
  SINGLE,
} from '@opentrons/shared-data'

import type {
  NozzleConfigurationStyle,
  PartialPrimaryNozzles,
  PrimaryNozzleConfigurationStyle,
} from '@opentrons/shared-data'

/** Standard SBS 96-well / Flex nozzle pitch in mm (matches shared-data pipette geometry nozzleMap). */
export const NOZZLE_PITCH_MM = 9

export interface NozzleOffset {
  x: number
  y: number
}

const ROWS = 8
const COLS = 12

function parsePrimaryRowCol(
  channels: number,
  nozzles: NozzleConfigurationStyle | undefined,
  primaryNozzle: PrimaryNozzleConfigurationStyle | undefined
): { row: number; col: number } {
  if (channels <= 1) return { row: 0, col: 0 }
  if (primaryNozzle == null || primaryNozzle.length < 2) {
    // Default primary nozzle is A1 (row 0, col 0); for 8-ch SINGLE without explicit primary, H1 is row 7.
    if (channels === 8 && nozzles === SINGLE) {
      return { row: ROWS - 1, col: 0 }
    }
    return { row: 0, col: 0 }
  }
  const row = Math.max(
    0,
    Math.min(ROWS - 1, primaryNozzle.charCodeAt(0) - 'A'.charCodeAt(0))
  )
  const parsedCol = Number.parseInt(primaryNozzle.slice(1), 10)
  const col = Number.isFinite(parsedCol)
    ? Math.max(0, Math.min(COLS - 1, parsedCol - 1))
    : 0
  return { row, col }
}

/**
 * Deck-space XY offset from the pipette's critical point (primary nozzle, e.g.
 * A1) to the geometric center of its nozzle array. Used to align the CAD head
 * (whose origin is the nozzle-array center) with the engine's critical point.
 *
 * Matches `shared-data/pipette/definitions/2/geometry` nozzleMap:
 * - A1 is the back-left nozzle; rows A..H extend in -Y at 9 mm pitch;
 *   columns 1..12 extend in +X at 9 mm pitch.
 */
export function getHeadCenterOffsetFromPrimary(
  channels: number,
  nozzles?: NozzleConfigurationStyle,
  primaryNozzle?: PrimaryNozzleConfigurationStyle
): NozzleOffset {
  if (channels <= 1) return { x: 0, y: 0 }
  const primary = parsePrimaryRowCol(channels, nozzles, primaryNozzle)
  const centerY = (primary.row - 3.5) * NOZZLE_PITCH_MM
  if (channels === 8) {
    return { x: 0, y: centerY }
  }
  const centerX = (5.5 - primary.col) * NOZZLE_PITCH_MM
  return { x: centerX, y: centerY }
}

/**
 * Deck-space XY offsets (relative to the pipette's critical point / primary
 * nozzle at `(0, 0)`) of every active nozzle that holds a tip when `hasTip`
 * is true.
 *
 * When `nozzles` is undefined (no partial-tip configuration in the protocol),
 * all physical channels on the pipette are active with A1 at `(0, 0)`.
 */
export function getActiveNozzleOffsets(
  channels: number,
  nozzles?: NozzleConfigurationStyle,
  primaryNozzle?: PrimaryNozzleConfigurationStyle
): NozzleOffset[] {
  if (channels <= 1) {
    return [{ x: 0, y: 0 }]
  }

  const style: NozzleConfigurationStyle = nozzles ?? ALL
  const primary = parsePrimaryRowCol(channels, nozzles, primaryNozzle)
  const relY = (row: number): number => (primary.row - row) * NOZZLE_PITCH_MM
  const relX = (col: number): number => (col - primary.col) * NOZZLE_PITCH_MM

  if (channels === 8) {
    if (style === SINGLE) {
      return [{ x: 0, y: 0 }]
    }
    if (style === PARTIAL_COLUMN) {
      const count =
        PARTIAL_NOZZLE_MAP[primaryNozzle as PartialPrimaryNozzles] ?? ROWS
      const offsets: NozzleOffset[] = []
      for (let row = ROWS - count; row < ROWS; row++) {
        offsets.push({ x: 0, y: relY(row) })
      }
      return offsets
    }
    // ALL or COLUMN on an 8-channel pipette uses all 8 nozzles (A1 at 0, H1 at -63).
    return Array.from({ length: ROWS }, (_, row) => ({ x: 0, y: relY(row) }))
  }

  // 96-channel pipette: 8 rows (A..H along -y) x 12 columns (1..12 along +x).
  if (style === SINGLE) {
    return [{ x: 0, y: 0 }]
  }
  if (style === COLUMN) {
    const col = primary.col === COLS - 1 ? COLS - 1 : 0
    return Array.from({ length: ROWS }, (_, row) => ({
      x: relX(col),
      y: relY(row),
    }))
  }
  if (style === ROW) {
    const row = primary.row === ROWS - 1 ? ROWS - 1 : 0
    return Array.from({ length: COLS }, (_, col) => ({
      x: relX(col),
      y: relY(row),
    }))
  }
  if (style === PARTIAL_COLUMN) {
    const count =
      PARTIAL_NOZZLE_MAP[primaryNozzle as PartialPrimaryNozzles] ?? ROWS
    const col = primary.col === COLS - 1 ? COLS - 1 : 0
    const offsets: NozzleOffset[] = []
    for (let row = ROWS - count; row < ROWS; row++) {
      offsets.push({ x: relX(col), y: relY(row) })
    }
    return offsets
  }

  // ALL: full 8x12 = 96 nozzle array (A1 at (0, 0), H12 at (+99, -63)).
  const all: NozzleOffset[] = []
  for (let col = 0; col < COLS; col++) {
    for (let row = 0; row < ROWS; row++) {
      all.push({ x: relX(col), y: relY(row) })
    }
  }
  return all
}
