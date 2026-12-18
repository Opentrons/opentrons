import type {
  InnerWellGeometry,
  LabwareDefinition,
  LabwareWell,
  UserDefinedVolumes,
  WellBottomShape,
  WellSegment,
} from '@opentrons/shared-data'

const BISECT_ITERATIONS = 24

/**
 * Volume (mm^3 = uL) of a single `WellSegment` from its `bottomHeight` up to
 * `bottomHeight + localH`, where `0 <= localH <= topHeight - bottomHeight`.
 */
function segmentVolumeAtLocalHeight(
  segment: WellSegment,
  localH: number
): number {
  const totalH = segment.topHeight - segment.bottomHeight
  if (localH <= 0 || totalH <= 0) return 0
  const h = Math.min(localH, totalH)
  const frac = h / totalH

  switch (segment.shape) {
    case 'conical': {
      const d0 = segment.bottomDiameter
      const d1 = d0 + (segment.topDiameter - d0) * frac
      return ((Math.PI * h) / 12) * (d0 * d0 + d0 * d1 + d1 * d1)
    }
    case 'cuboidal': {
      const x0 = segment.bottomXDimension
      const y0 = segment.bottomYDimension
      const x1 = x0 + (segment.topXDimension - x0) * frac
      const y1 = y0 + (segment.topYDimension - y0) * frac
      return (h / 6) * (x0 * y0 + x1 * y1 + (x0 + x1) * (y0 + y1))
    }
    case 'spherical': {
      // Spherical cap measured from the bottom of the sphere (z = 0).
      const R = segment.radiusOfCurvature
      const capVol = (z: number): number =>
        ((Math.PI * z * z) / 3) * (3 * R - z)
      return Math.max(
        0,
        capVol(segment.bottomHeight + h) - capVol(segment.bottomHeight)
      )
    }
    case 'squaredcone':
    case 'roundedcuboid': {
      const circleArea = Math.PI * Math.pow(segment.circleDiameter / 2, 2)
      const rectArea = segment.rectangleXDimension * segment.rectangleYDimension
      const a0 =
        segment.bottomCrossSection === 'circular' ? circleArea : rectArea
      const a1Total =
        segment.bottomCrossSection === 'circular' ? rectArea : circleArea
      const s0 = Math.sqrt(a0)
      const s1 = s0 + (Math.sqrt(a1Total) - s0) * frac
      return (h / 3) * (s0 * s0 + s0 * s1 + s1 * s1)
    }
    default:
      return 0
  }
}

/**
 * Solves height (mm from well bottom) for `volumeUl` inside an `InnerWellGeometry`
 * by walking its sections bottom-to-top and bisecting within the containing section.
 */
function heightFromInnerWellGeometry(
  volumeUl: number,
  geometry: InnerWellGeometry,
  maxDepth: number
): number {
  if (volumeUl <= 0 || geometry.sections.length === 0) return 0
  const sections = [...geometry.sections].sort(
    (a, b) => a.bottomHeight - b.bottomHeight
  )

  let remaining = volumeUl
  for (const section of sections) {
    const segH = section.topHeight - section.bottomHeight
    if (segH <= 0) continue
    const segVol = segmentVolumeAtLocalHeight(section, segH)
    if (remaining <= segVol) {
      let lo = 0
      let hi = segH
      for (let i = 0; i < BISECT_ITERATIONS; i++) {
        const mid = (lo + hi) / 2
        if (segmentVolumeAtLocalHeight(section, mid) < remaining) {
          lo = mid
        } else {
          hi = mid
        }
      }
      return Math.min(maxDepth, section.bottomHeight + (lo + hi) / 2)
    }
    remaining -= segVol
  }

  const top = sections[sections.length - 1].topHeight
  return Math.min(maxDepth, top)
}

/**
 * Solves height (mm) for `volumeUl` via piecewise linear interpolation over a
 * `UserDefinedVolumes` height-to-volume table.
 */
function heightFromUserDefinedVolumes(
  volumeUl: number,
  table: UserDefinedVolumes,
  maxDepth: number
): number {
  if (volumeUl <= 0 || table.heightToVolumeMap.length === 0) return 0
  const pairs = [...table.heightToVolumeMap].sort((a, b) => a.volume - b.volume)
  if (volumeUl <= pairs[0].volume) {
    return pairs[0].volume > 0
      ? (volumeUl / pairs[0].volume) * pairs[0].height
      : 0
  }
  for (let i = 1; i < pairs.length; i++) {
    const prev = pairs[i - 1]
    const curr = pairs[i]
    if (volumeUl <= curr.volume) {
      const dv = curr.volume - prev.volume
      const frac = dv > 0 ? (volumeUl - prev.volume) / dv : 0
      return Math.min(
        maxDepth,
        prev.height + frac * (curr.height - prev.height)
      )
    }
  }
  return Math.min(maxDepth, pairs[pairs.length - 1].height)
}

function getWellBottomShape(
  definition: LabwareDefinition,
  wellName: string
): WellBottomShape {
  for (const group of definition.groups) {
    if (
      group.wells.includes(wellName) &&
      group.metadata.wellBottomShape != null
    ) {
      return group.metadata.wellBottomShape
    }
  }
  return 'flat'
}

/**
 * Approximate height (mm) from well capacity (`totalLiquidVolume`), depth, and
 * `wellBottomShape` (`'flat' | 'u' | 'v'`) when `innerLabwareGeometry` is absent.
 */
function heightFromCapacityAndShape(
  volumeUl: number,
  well: LabwareWell,
  bottomShape: WellBottomShape
): number {
  const depth = well.depth
  if (volumeUl <= 0 || depth <= 0) return 0

  const topArea =
    well.shape === 'circular'
      ? Math.PI * Math.pow(well.diameter / 2, 2)
      : well.xDimension * well.yDimension
  const radius =
    well.shape === 'circular'
      ? well.diameter / 2
      : Math.min(well.xDimension, well.yDimension) / 2
  const maxVol =
    well.totalLiquidVolume > 0 ? well.totalLiquidVolume : topArea * depth
  if (maxVol <= 0) return 0
  if (volumeUl >= maxVol) return depth

  if (bottomShape === 'flat' || radius <= 0) {
    return Math.min(depth, (volumeUl / maxVol) * depth)
  }

  if (bottomShape === 'v') {
    // Conical bottom of height hCone; effective cross-section A_eff is solved
    // so total volume at z = depth equals maxVol exactly:
    //   maxVol = A_eff * (depth - (2/3) * hCone), vCone = (1/3) * A_eff * hCone.
    const boxVol = topArea * depth
    const inferredConeH =
      topArea > 0 && maxVol < boxVol
        ? Math.min(depth * 0.6, (boxVol - maxVol) / ((2 / 3) * topArea))
        : Math.min(depth * 0.35, radius)
    const hCone = Math.min(depth, Math.max(0.1, inferredConeH))
    const effArea = maxVol / Math.max(1e-6, depth - (2 / 3) * hCone)
    const vCone = (1 / 3) * effArea * hCone
    if (volumeUl <= vCone) {
      return hCone * Math.cbrt(volumeUl / vCone)
    }
    return Math.min(depth, hCone + (volumeUl - vCone) / effArea)
  }

  // 'u' (hemispherical / rounded bottom): bottom height hRound = min(depth, radius).
  // Total volume at z = depth equals maxVol:
  //   maxVol = A_eff * (depth - (1/3) * hRound), vRound = (2/3) * A_eff * hRound.
  const hRound = Math.min(depth, Math.max(0.1, radius))
  const effArea = maxVol / Math.max(1e-6, depth - (1 / 3) * hRound)
  const vRound = (2 / 3) * effArea * hRound
  if (volumeUl <= vRound) {
    // Spherical cap volume fraction for u = h / hRound in [0, 1]:
    //   V(h) / V(hRound) = u^2 * (3 - u) / 2
    const targetFrac = volumeUl / vRound
    let lo = 0
    let hi = 1
    for (let i = 0; i < BISECT_ITERATIONS; i++) {
      const mid = (lo + hi) / 2
      if ((mid * mid * (3 - mid)) / 2 < targetFrac) {
        lo = mid
      } else {
        hi = mid
      }
    }
    return hRound * ((lo + hi) / 2)
  }
  return Math.min(depth, hRound + (volumeUl - vRound) / effArea)
}

/**
 * Accurate liquid height (mm from the well bottom) for `volumeUl` in `wellName`
 * of `definition`.
 *
 * 1. Uses `definition.innerLabwareGeometry[well.geometryDefinitionId]` when
 *    present (both `InnerWellGeometry` sections and `UserDefinedVolumes` tables).
 * 2. Otherwise approximates using `well.totalLiquidVolume`, `well.depth`, and
 *    the group's `wellBottomShape` (`'flat' | 'u' | 'v'`).
 */
export function getWellLiquidHeightMm(
  volumeUl: number,
  definition: LabwareDefinition,
  wellName: string
): number {
  const well = definition.wells[wellName]
  if (well == null || volumeUl <= 0) return 0

  const geometryId = well.geometryDefinitionId
  const innerGeometry =
    geometryId != null ? definition.innerLabwareGeometry?.[geometryId] : null

  if (innerGeometry != null) {
    if ('sections' in innerGeometry) {
      return heightFromInnerWellGeometry(volumeUl, innerGeometry, well.depth)
    }
    if ('heightToVolumeMap' in innerGeometry) {
      return heightFromUserDefinedVolumes(volumeUl, innerGeometry, well.depth)
    }
  }

  return heightFromCapacityAndShape(
    volumeUl,
    well,
    getWellBottomShape(definition, wellName)
  )
}
