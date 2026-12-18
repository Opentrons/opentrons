import { describe, expect, it } from 'vitest'

import { getWellLiquidHeightMm } from '../wellLiquid'

import type { LabwareDefinition2 } from '@opentrons/shared-data'

function makeLabware(
  overrides: Partial<LabwareDefinition2>
): LabwareDefinition2 {
  return {
    schemaVersion: 2,
    wells: {
      A1: {
        shape: 'circular',
        diameter: 6,
        depth: 20,
        totalLiquidVolume: 200,
        x: 10,
        y: 10,
        z: 0,
      },
    },
    groups: [{ wells: ['A1'], metadata: {} }],
    ...overrides,
  } as unknown as LabwareDefinition2
}

describe('getWellLiquidHeightMm', () => {
  it('uses InnerWellGeometry conical + spherical sections when present', () => {
    const def = makeLabware({
      wells: {
        A1: {
          shape: 'circular',
          diameter: 6,
          depth: 20,
          totalLiquidVolume: 200,
          x: 10,
          y: 10,
          z: 0,
          geometryDefinitionId: 'pcrWell',
        },
      },
      innerLabwareGeometry: {
        pcrWell: {
          sections: [
            // Top cylinder: d=6 from z=6 to z=20 (area = 9*pi = 28.274 mm^2)
            {
              shape: 'conical',
              bottomDiameter: 6,
              topDiameter: 6,
              bottomHeight: 6,
              topHeight: 20,
            },
            // Bottom cone: d=0 -> d=6 from z=0 to z=6 (volume = (pi/12)*6*36 = 18*pi = 56.549 uL)
            {
              shape: 'conical',
              bottomDiameter: 0,
              topDiameter: 6,
              bottomHeight: 0,
              topHeight: 6,
            },
          ],
        },
      },
    })

    const coneVol = 18 * Math.PI
    // Exactly fills the bottom cone -> height 6 mm.
    expect(getWellLiquidHeightMm(coneVol, def, 'A1')).toBeCloseTo(6, 3)
    // Half the cone volume -> height = 6 * cbrt(0.5) ≈ 4.762 mm.
    expect(getWellLiquidHeightMm(coneVol / 2, def, 'A1')).toBeCloseTo(
      6 * Math.cbrt(0.5),
      3
    )
    // Cone + 5 mm of upper cylinder -> height 11 mm.
    const extraVol = 5 * 9 * Math.PI
    expect(getWellLiquidHeightMm(coneVol + extraVol, def, 'A1')).toBeCloseTo(
      11,
      3
    )
  })

  it('interpolates UserDefinedVolumes heightToVolumeMap when present', () => {
    const def = makeLabware({
      wells: {
        A1: {
          shape: 'circular',
          diameter: 6,
          depth: 20,
          totalLiquidVolume: 200,
          x: 10,
          y: 10,
          z: 0,
          geometryDefinitionId: 'custom',
        },
      },
      innerLabwareGeometry: {
        custom: {
          heightToVolumeMap: [
            { height: 0, volume: 0 },
            { height: 10, volume: 50 },
            { height: 20, volume: 200 },
          ],
        },
      },
    })
    expect(getWellLiquidHeightMm(25, def, 'A1')).toBeCloseTo(5)
    expect(getWellLiquidHeightMm(125, def, 'A1')).toBeCloseTo(15)
  })

  it('approximates height from totalLiquidVolume and wellBottomShape when innerLabwareGeometry is absent', () => {
    const flatDef = makeLabware({
      groups: [{ wells: ['A1'], metadata: { wellBottomShape: 'flat' } }],
    })
    const uDef = makeLabware({
      groups: [{ wells: ['A1'], metadata: { wellBottomShape: 'u' } }],
    })
    const vDef = makeLabware({
      groups: [{ wells: ['A1'], metadata: { wellBottomShape: 'v' } }],
    })

    // Small volume sits higher in V-bottom than U-bottom, and higher in U-bottom than flat.
    const hFlat = getWellLiquidHeightMm(20, flatDef, 'A1')
    const hU = getWellLiquidHeightMm(20, uDef, 'A1')
    const hV = getWellLiquidHeightMm(20, vDef, 'A1')
    expect(hFlat).toBeCloseTo(2) // 20 / 200 * 20
    expect(hU).toBeGreaterThan(hFlat)
    expect(hV).toBeGreaterThan(hU)

    // Full capacity reaches well depth for all shapes.
    expect(getWellLiquidHeightMm(200, flatDef, 'A1')).toBeCloseTo(20)
    expect(getWellLiquidHeightMm(200, uDef, 'A1')).toBeCloseTo(20)
    expect(getWellLiquidHeightMm(200, vDef, 'A1')).toBeCloseTo(20)
  })
})
