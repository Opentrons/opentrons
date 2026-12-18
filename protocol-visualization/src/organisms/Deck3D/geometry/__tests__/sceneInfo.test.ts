import { describe, expect, it } from 'vitest'

import { computeStepSceneInfo } from '../sceneInfo'

import type { InvariantContext } from '@opentrons/step-generation'

// Only the index guards are exercised here. Full scene numbers are checked in
// the browser against the StackerAnalysis fixture.
const emptyContext = {} as InvariantContext

describe('computeStepSceneInfo', () => {
  it('returns null when there is no command at the index', () => {
    expect(
      computeStepSceneInfo({
        commands: [],
        index: 0,
        invariantContext: emptyContext,
        liquids: [],
      })
    ).toBeNull()
  })

  it('returns null for a negative index', () => {
    expect(
      computeStepSceneInfo({
        commands: [],
        index: -1,
        invariantContext: emptyContext,
        liquids: [],
      })
    ).toBeNull()
  })
})
