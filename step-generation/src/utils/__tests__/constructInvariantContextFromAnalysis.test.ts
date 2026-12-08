import { describe, expect, it } from 'vitest'

import { WASTE_CHUTE_CUTOUT } from '@opentrons/shared-data'

import { constructInvariantContextFromAnalysis } from '../constructInvariantContextFromAnalysis'

import type {
  LabwareLocation,
  ProtocolAnalysisOutput,
  RunTimeCommand,
} from '@opentrons/shared-data'

const JSON_CONFIG: ProtocolAnalysisOutput['config'] = {
  protocolType: 'json',
  schemaVersion: 8,
}

function moveLabwareCommand(newLocation: LabwareLocation): RunTimeCommand {
  return {
    id: 'move-labware',
    createdAt: '2026-01-01T00:00:00.000Z',
    startedAt: null,
    completedAt: null,
    status: 'succeeded',
    commandType: 'moveLabware',
    params: {
      labwareId: 'lid-1',
      newLocation,
      strategy: 'usingGripper',
    },
  } as RunTimeCommand
}

function buildAnalysis(commands: RunTimeCommand[]): ProtocolAnalysisOutput {
  return {
    commands,
    labware: [],
    liquids: [],
    modules: [],
    pipettes: [],
  } as unknown as ProtocolAnalysisOutput
}

function wasteChuteFrom(commands: RunTimeCommand[]) {
  const context = constructInvariantContextFromAnalysis(
    buildAnalysis(commands),
    JSON_CONFIG,
    new Date('2026-01-01T00:00:00.000Z')
  )
  return Object.values(context.wasteChuteEntities)
}

describe('constructInvariantContextFromAnalysis', () => {
  it('creates a waste chute when labware is moved to gripperWasteChute', () => {
    const wasteChutes = wasteChuteFrom([
      moveLabwareCommand({ addressableAreaName: 'gripperWasteChute' }),
    ])

    expect(wasteChutes).toHaveLength(1)
    expect(wasteChutes[0]).toMatchObject({
      pythonName: 'waste_chute',
      location: WASTE_CHUTE_CUTOUT,
    })
    expect(wasteChutes[0].id).toContain('gripperWasteChute')
  })

  it('creates a waste chute when labware is moved to wasteChuteLocation', () => {
    const wasteChutes = wasteChuteFrom([
      moveLabwareCommand('wasteChuteLocation'),
    ])

    expect(wasteChutes).toEqual([
      expect.objectContaining({
        pythonName: 'waste_chute',
        location: WASTE_CHUTE_CUTOUT,
      }),
    ])
  })

  it('does not create a waste chute for a moveLabware to a deck slot', () => {
    const wasteChutes = wasteChuteFrom([
      moveLabwareCommand({ addressableAreaName: 'C2' }),
    ])

    expect(wasteChutes).toEqual([])
  })
})
