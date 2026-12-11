import { beforeEach, describe, expect, it, vi } from 'vitest'

import { TC_MODULE_LOCATION_OT3 } from '../../constants'
import { getCutoutDisplayName } from '../../fixtures'
import { getSlotDisplayNameFromAAWithFakes } from '../deckConfiguration/getVisualSlotFrom'
import { getLocationsFrozenByCommand } from '../getLocationsFrozenByCommand'

import type { AddressableAreaName } from '../../../deck'
import type { LabwareLocationSequence, RunTimeCommand } from '../../../protocol'
import type { LoadedModule } from '../../types'
import type { StackItem } from '../getStackedItemsOnStartingDeck'

vi.mock('../../fixtures')
vi.mock('../deckConfiguration/getVisualSlotFrom')

const STACKER_MODULE = {
  id: 'stackerId',
  model: 'flexStackerModuleV1',
  location: { slotName: 'D3' },
} as LoadedModule
const TC_MODULE = {
  id: 'tcId',
  model: 'thermocyclerModuleV2',
  location: { slotName: 'B1' },
} as LoadedModule
const TEMP_MODULE = {
  id: 'tempId',
  model: 'temperatureModuleV2',
  location: { slotName: 'C1' },
} as LoadedModule
const MODULES = [STACKER_MODULE, TC_MODULE, TEMP_MODULE]

const labware = (labwareId: string, lidId?: string): StackItem => ({
  labwareId,
  lidId,
  definitionUri: 'uri',
  displayName: 'name',
})

// labware1 (with a lid) is at A1, and labware2 is on a module at C1
const STACKS = {
  A1: { stack: [labware('labware1', 'lid1')] },
  C1: {
    stack: [
      labware('labware2'),
      {
        moduleId: 'tempId',
        moduleModel: 'temperatureModuleV2',
        moduleSlotName: 'C1',
      },
    ] as StackItem[],
  },
  offDeck: { stack: [labware('offDeckLabware')] },
}

const cutoutSequence = (cutoutId: string): LabwareLocationSequence => [
  { kind: 'onCutoutFixture', cutoutId, possibleCutoutFixtureIds: [] },
]
const OFF_DECK_SEQUENCE: LabwareLocationSequence = [
  { kind: 'notOnDeck', logicalLocationName: 'offDeck' },
]
const HOPPER_SEQUENCE: LabwareLocationSequence = [
  { kind: 'inStackerHopper', moduleId: 'stackerId' },
]

const makeCommand = (
  commandType: string,
  params: object = {},
  result?: object
): RunTimeCommand =>
  ({
    id: 'cmd',
    key: 'cmd',
    status: 'succeeded',
    createdAt: '',
    commandType,
    params,
    result,
  }) as unknown as RunTimeCommand

const getFrozen = (command: RunTimeCommand): string[] =>
  getLocationsFrozenByCommand(command, MODULES, STACKS)

describe('getLocationsFrozenByCommand', () => {
  beforeEach(() => {
    // cutout 'cutoutA1' => 'A1', and area 'areaOfD2' => 'D2'
    vi.mocked(getCutoutDisplayName).mockImplementation(
      cutoutId => cutoutId.replace('cutout', '') as any
    )
    vi.mocked(getSlotDisplayNameFromAAWithFakes).mockImplementation(
      areaName => areaName.replace('areaOf', '') as any
    )
  })

  describe('moveLabware', () => {
    it('freezes the origin and destination', () => {
      const command = makeCommand(
        'moveLabware',
        { labwareId: 'labware1', newLocation: { slotName: 'A2' } },
        {
          originLocationSequence: cutoutSequence('cutoutA1'),
          immediateDestinationLocationSequence: cutoutSequence('cutoutA2'),
          eventualDestinationLocationSequence: cutoutSequence('cutoutA2'),
        }
      )
      expect(getFrozen(command)).toEqual(['A2', 'A1'])
    })

    it('freezes the thermocycler location when moving onto a thermocycler', () => {
      const command = makeCommand(
        'moveLabware',
        { labwareId: 'labware1', newLocation: { moduleId: 'tcId' } },
        {
          originLocationSequence: OFF_DECK_SEQUENCE,
          eventualDestinationLocationSequence: [
            { kind: 'onModule', moduleId: 'tcId' },
            ...cutoutSequence('cutoutB1'),
          ],
        }
      )
      expect(getFrozen(command)).toEqual([TC_MODULE_LOCATION_OT3])
    })

    it('does not freeze off deck origins or destinations', () => {
      const command = makeCommand(
        'moveLabware',
        { labwareId: 'labware1', newLocation: 'offDeck' },
        {
          originLocationSequence: cutoutSequence('cutoutA1'),
          eventualDestinationLocationSequence: OFF_DECK_SEQUENCE,
        }
      )
      expect(getFrozen(command)).toEqual(['A1'])
    })

    it('freezes the destination from params when there is no result', () => {
      expect(
        getFrozen(
          makeCommand('moveLabware', { newLocation: { slotName: 'C3' } })
        )
      ).toEqual(['C3'])
      expect(
        getFrozen(
          makeCommand('moveLabware', { newLocation: { moduleId: 'tempId' } })
        )
      ).toEqual(['C1'])
      expect(
        getFrozen(
          makeCommand('moveLabware', {
            newLocation: { addressableAreaName: 'areaOfD2' },
          })
        )
      ).toEqual(['D2'])
    })

    it('freezes the location of the labware being moved onto', () => {
      const command = makeCommand('moveLabware', {
        newLocation: { labwareId: 'labware1' },
      })
      expect(getFrozen(command)).toEqual(['A1'])
    })
  })

  it('freezes the destination of unsafe/placeLabware', () => {
    const command = makeCommand('unsafe/placeLabware', {
      labwareURI: 'uri',
      location: { addressableAreaName: 'areaOfD2' as AddressableAreaName },
    })
    expect(getFrozen(command)).toEqual(['D2'])
  })

  it('freezes the area tips are dropped into', () => {
    const command = makeCommand('moveToAddressableAreaForDropTip', {
      pipetteId: 'pipette',
      addressableAreaName: 'areaOfA3',
    })
    expect(getFrozen(command)).toEqual(['A3'])
  })

  describe('commands interacting with a labware', () => {
    it.each([
      'aspirate',
      'aspirateWhileTracking',
      'dispense',
      'dispenseWhileTracking',
      'blowout',
      'pressureDispense',
      'pickUpTip',
      'dropTip',
      'touchTip',
      'liquidProbe',
      'tryLiquidProbe',
      'sealPipetteToTip',
      'unsealPipetteFromTip',
      'moveToWell',
    ])('%s freezes the location of the labware', commandType => {
      expect(
        getFrozen(makeCommand(commandType, { labwareId: 'labware1' }))
      ).toEqual(['A1'])
    })

    it('freezes the slot of labware on a module', () => {
      expect(
        getFrozen(makeCommand('dispense', { labwareId: 'labware2' }))
      ).toEqual(['C1'])
    })

    it('finds the location of a lid', () => {
      expect(getFrozen(makeCommand('aspirate', { labwareId: 'lid1' }))).toEqual(
        ['A1']
      )
    })

    it('freezes nothing for off deck or unknown labware', () => {
      expect(
        getFrozen(makeCommand('dispense', { labwareId: 'offDeckLabware' }))
      ).toEqual([])
      expect(
        getFrozen(makeCommand('dispense', { labwareId: 'unknown' }))
      ).toEqual([])
    })
  })

  describe('module commands', () => {
    it.each([
      ['temperatureModule/setTargetTemperature', 'tempId', 'C1'],
      ['temperatureModule/deactivate', 'tempId', 'C1'],
      ['heaterShaker/closeLabwareLatch', 'tempId', 'C1'],
      ['magneticModule/engage', 'tempId', 'C1'],
      ['absorbanceReader/closeLid', 'tempId', 'C1'],
      ['thermocycler/closeLid', 'tcId', TC_MODULE_LOCATION_OT3],
      ['thermocycler/runProfile', 'tcId', TC_MODULE_LOCATION_OT3],
    ])('%s freezes the module location', (commandType, moduleId, location) => {
      expect(getFrozen(makeCommand(commandType, { moduleId }))).toEqual([
        location,
      ])
    })

    it.each([
      'temperatureModule/waitForTemperature',
      'thermocycler/waitForBlockTemperature',
      'thermocycler/waitForLidTemperature',
      'thermocycler/awaitProfileComplete',
      'heaterShaker/waitForTemperature',
      'absorbanceReader/read',
      'calibration/calibrateModule',
    ])('%s freezes nothing', commandType => {
      expect(
        getFrozen(makeCommand(commandType, { moduleId: 'tempId' }))
      ).toEqual([])
    })

    it('freezes nothing for a module that is not loaded', () => {
      expect(
        getFrozen(
          makeCommand('temperatureModule/deactivate', { moduleId: 'unknown' })
        )
      ).toEqual([])
    })
  })

  describe('flex stacker commands', () => {
    it('freezes the hopper and shuttle destination for retrieve', () => {
      const command = makeCommand(
        'flexStacker/retrieve',
        { moduleId: 'stackerId' },
        {
          originalPrimaryLocationSequence: HOPPER_SEQUENCE,
          primaryLocationSequence: cutoutSequence('cutoutD4'),
        }
      )
      expect(getFrozen(command)).toEqual(['STACKER D', 'D4'])
    })

    it('freezes the hopper and origin for store', () => {
      const command = makeCommand(
        'flexStacker/store',
        { moduleId: 'stackerId', strategy: 'automatic' },
        {
          primaryOriginLocationSequence: cutoutSequence('cutoutD4'),
          eventualDestinationLocationSequence: HOPPER_SEQUENCE,
        }
      )
      expect(getFrozen(command)).toEqual(['STACKER D', 'D4'])
    })

    it('freezes the hopper for empty', () => {
      const command = makeCommand(
        'flexStacker/empty',
        { moduleId: 'stackerId' },
        {
          originalPrimaryLabwareLocationSequences: [
            HOPPER_SEQUENCE,
            HOPPER_SEQUENCE,
          ],
        }
      )
      expect(getFrozen(command)).toEqual(['STACKER D'])
    })

    it.each([
      'flexStacker/fill',
      'flexStacker/fillItems',
      'flexStacker/openLatch',
      'flexStacker/closeLatch',
      'flexStacker/prepareShuttle',
      'unsafe/flexStacker/manualRetrieve',
    ])('%s freezes the hopper', commandType => {
      expect(
        getFrozen(makeCommand(commandType, { moduleId: 'stackerId' }))
      ).toEqual(['STACKER D'])
    })

    it.each([
      'flexStacker/setStoredLabware',
      'flexStacker/setStoredLabwareItems',
    ])('%s freezes nothing', commandType => {
      expect(
        getFrozen(makeCommand(commandType, { moduleId: 'stackerId' }))
      ).toEqual([])
    })
  })

  it.each([
    ['loadLabware', { location: { slotName: 'A1' } }],
    ['loadLidStack', { location: { slotName: 'A1' } }],
    ['loadLid', { location: { labwareId: 'labware1' } }],
    ['loadModule', { moduleId: 'tempId', location: { slotName: 'C1' } }],
    ['loadLiquid', { labwareId: 'labware1' }],
    ['reloadLabware', { labwareId: 'labware1' }],
    ['setTipState', { labwareId: 'labware1' }],
    ['getNextTip', { pipetteId: 'p', labwareIds: ['labware1'] }],
    ['moveToSlot', { pipetteId: 'p', slotName: 'A1' }],
    ['moveToAddressableArea', { addressableAreaName: 'areaOfA1' }],
    ['aspirateInPlace', { pipetteId: 'p' }],
    ['dropTipInPlace', { pipetteId: 'p' }],
    ['home', {}],
    ['comment', { message: 'hi' }],
    ['delay', { seconds: 1 }],
  ])('%s freezes nothing', (commandType, params) => {
    expect(getFrozen(makeCommand(commandType, params))).toEqual([])
  })

  it('returns each location once', () => {
    const command = makeCommand(
      'moveLabware',
      { labwareId: 'labware1', newLocation: { slotName: 'A1' } },
      { originLocationSequence: cutoutSequence('cutoutA1') }
    )
    expect(getFrozen(command)).toEqual(['A1'])
  })
})
