import { describe, expect, it } from 'vitest'

import { getActivePipetteId } from '../utils'

import type { LoadedPipette } from '@opentrons/shared-data'

const pipette = (
  id: string,
  pipetteName: LoadedPipette['pipetteName'],
  mount: LoadedPipette['mount'] = 'left'
): LoadedPipette => ({ id, pipetteName, mount })

describe('getActivePipetteId', () => {
  it('returns null when the protocol has no pipettes', () => {
    expect(getActivePipetteId([])).toBeNull()
  })

  it('selects the pipette with the highest channel count', () => {
    const leftDut = pipette('left-dut', 'p1000_multi_flex', 'left')
    const rightReference = pipette(
      'right-reference',
      'p1000_single_flex',
      'right'
    )

    expect(getActivePipetteId([leftDut, rightReference])).toBe('left-dut')
    expect(getActivePipetteId([rightReference, leftDut])).toBe('left-dut')
  })

  it('keeps the first pipette when channel counts are equal', () => {
    const leftDut = pipette('left-dut', 'p1000_single_flex', 'left')
    const rightReference = pipette(
      'right-reference',
      'p1000_single_flex',
      'right'
    )

    expect(getActivePipetteId([leftDut, rightReference])).toBe('left-dut')
    expect(getActivePipetteId([rightReference, leftDut])).toBe('left-dut')
  })
})
