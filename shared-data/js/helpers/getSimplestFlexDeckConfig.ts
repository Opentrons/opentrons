import {
  FLEX_ROBOT_TYPE,
  SINGLE_CENTER_SLOT_FIXTURE,
  SINGLE_LEFT_SLOT_FIXTURE,
  SINGLE_RIGHT_SLOT_FIXTURE,
} from '../constants'
import { getAddressableAreaFromSlotId } from '../fixtures'
import { getMainFixtureIdForAA } from './deckConfiguration/getFixtureFrom'
import { getAddressableAreasInProtocol } from './getAddressableAreasInProtocol'
import { getDeckDefFromRobotType } from './getDeckDefFromRobotType'

import type { AddressableAreaName, CutoutFixtureId, CutoutId } from '../../deck'
import type { ProtocolAnalysisOutput } from '../../protocol'
import type {
  AddressableArea,
  CompletedProtocolAnalysis,
  CutoutConfig,
  CutoutFixture,
  CutoutFixtureGroup,
  DeckConfiguration,
  DeckDefinition,
} from '../types'

export interface CutoutConfigProtocolSpec extends CutoutConfig {
  requiredAddressableAreas: AddressableAreaName[]
}

export interface CutoutConfigAndCompatibility extends CutoutConfigProtocolSpec {
  compatibleCutoutFixtureIds: CutoutFixtureId[]
}

// TODO: (tz, 2026-02-03) remove this and once FLEX_SIMPLEST_DECK_CONFIG_PROTOCOL_SPEC is using the getEmptyDeckConfiguration https://opentrons.atlassian.net/browse/AUTH-2736
export const FLEX_SIMPLEST_DECK_CONFIG: DeckConfiguration = [
  { cutoutId: 'cutoutA1', cutoutFixtureId: 'singleLeftSlot' },
  { cutoutId: 'cutoutB1', cutoutFixtureId: 'singleLeftSlot' },
  { cutoutId: 'cutoutC1', cutoutFixtureId: 'singleLeftSlot' },
  { cutoutId: 'cutoutD1', cutoutFixtureId: 'singleLeftSlot' },
  { cutoutId: 'cutoutA2', cutoutFixtureId: 'singleCenterSlot' },
  { cutoutId: 'cutoutB2', cutoutFixtureId: 'singleCenterSlot' },
  { cutoutId: 'cutoutC2', cutoutFixtureId: 'singleCenterSlot' },
  { cutoutId: 'cutoutD2', cutoutFixtureId: 'singleCenterSlot' },
  { cutoutId: 'cutoutA3', cutoutFixtureId: 'singleRightSlot' },
  { cutoutId: 'cutoutB3', cutoutFixtureId: 'singleRightSlot' },
  { cutoutId: 'cutoutC3', cutoutFixtureId: 'singleRightSlot' },
  { cutoutId: 'cutoutD3', cutoutFixtureId: 'singleRightSlot' },
]

export const FLEX_SIMPLEST_DECK_CONFIG_PROTOCOL_SPEC: CutoutConfigProtocolSpec[] =
  FLEX_SIMPLEST_DECK_CONFIG.map(config => ({
    ...config,
    requiredAddressableAreas: [],
  }))

export const getEmptyDeckConfiguration = (
  deckDef: DeckDefinition
): DeckConfiguration => {
  const singleSlotItems = deckDef.cutoutFixtures.filter(
    fixture =>
      fixture.id === SINGLE_LEFT_SLOT_FIXTURE ||
      fixture.id === SINGLE_CENTER_SLOT_FIXTURE ||
      fixture.id === SINGLE_RIGHT_SLOT_FIXTURE
  )
  // Map cutoutId to cutout fixture config
  const emptyDeckConfiguration: DeckConfiguration = singleSlotItems.flatMap(
    fixture =>
      Object.keys(fixture.providesAddressableAreas).map(cutoutId => ({
        cutoutId: cutoutId as CutoutId,
        cutoutFixtureId: fixture.id as CutoutFixtureId,
      }))
  )
  return emptyDeckConfiguration
}

export function getSimplestDeckConfigForProtocol(
  protocolAnalysis: CompletedProtocolAnalysis | ProtocolAnalysisOutput | null
): CutoutConfigProtocolSpec[] {
  // TODO(BC, 2023-11-06): abstract out the robot type
  const deckDef = getDeckDefFromRobotType(FLEX_ROBOT_TYPE)
  const addressableAreas =
    protocolAnalysis != null
      ? getAddressableAreasInProtocol(protocolAnalysis, deckDef)
      : []
  // iterates through the list of required addressable areas for the protocol
  const simplestDeckConfig = addressableAreas.reduce<
    CutoutConfigProtocolSpec[]
  >((acc, addressableArea) => {
    // finds all cutout fixtures that provide this addressable area
    const cutoutFixturesForAddressableArea =
      getCutoutFixturesForAddressableAreas(
        [addressableArea],
        deckDef.cutoutFixtures
      )
    // grabs the cutout id for the addressable area
    const cutoutIdForAddressableArea = getCutoutIdForAddressableArea(
      addressableArea,
      cutoutFixturesForAddressableArea
    )
    // grabs all possible cutout fixtures for that cutout id
    const cutoutFixturesForCutoutId =
      cutoutIdForAddressableArea != null
        ? getCutoutFixturesForCutoutId(
            cutoutIdForAddressableArea,
            deckDef.cutoutFixtures
          )
        : null
    // this grabs the previously found CutoutConfig if we've already added one to our acc
    // for a different addressable area required by the same CutoutId
    const existingCutoutConfig = acc.find(
      cutoutConfig => cutoutConfig.cutoutId === cutoutIdForAddressableArea
    )

    if (
      existingCutoutConfig != null &&
      cutoutFixturesForCutoutId != null &&
      cutoutIdForAddressableArea != null
    ) {
      // finds what index in our acc that the `existingCutoutConfig` is at so that
      // we know which item to swap out with a new CutoutConfig that provides the previously
      // and newly found addressable areas
      const accIndex = acc.findIndex(
        ({ cutoutId }) => cutoutId === cutoutIdForAddressableArea
      )
      // what addressable areas we've already looped through and added to this cutout
      const previousRequiredAAs = acc[accIndex]?.requiredAddressableAreas
      const allNextRequiredAddressableAreas =
        previousRequiredAAs != null &&
        previousRequiredAAs.includes(addressableArea)
          ? previousRequiredAAs
          : [...previousRequiredAAs, addressableArea]
      // check for the next compatible fixture for the new, longer list of addressable areas
      const nextCompatibleCutoutFixture = getSimplestFixtureForAddressableAreas(
        cutoutIdForAddressableArea,
        allNextRequiredAddressableAreas,
        cutoutFixturesForCutoutId
      )

      // this logic swaps out the newly found cutoutfixture id with the existing one
      // that was added for the last addressable area we referenced
      if (nextCompatibleCutoutFixture != null) {
        return [
          ...acc.slice(0, accIndex),
          {
            cutoutId: cutoutIdForAddressableArea,
            cutoutFixtureId: nextCompatibleCutoutFixture.id,
            requiredAddressableAreas: allNextRequiredAddressableAreas,
          },
          ...acc.slice(accIndex + 1),
        ]
      }
    }
    return acc
  }, FLEX_SIMPLEST_DECK_CONFIG_PROTOCOL_SPEC)
  return simplestDeckConfig
}

export function getCutoutFixturesForAddressableAreas(
  addressableAreas: AddressableAreaName[],
  cutoutFixtures: CutoutFixture[]
): CutoutFixture[] {
  return cutoutFixtures.filter(cutoutFixture =>
    Object.values(cutoutFixture.providesAddressableAreas).some(providedAAs =>
      addressableAreas.every(aa => providedAAs.includes(aa))
    )
  )
}

export function getCutoutFixturesForCutoutId(
  cutoutId: CutoutId,
  cutoutFixtures: CutoutFixture[]
): CutoutFixture[] {
  return cutoutFixtures.filter(cutoutFixture =>
    cutoutFixture.mayMountTo.some(mayMountTo => mayMountTo.includes(cutoutId))
  )
}

export function getCutoutIdForSlotName(
  slotName: string,
  deckDef: DeckDefinition
): CutoutId | null {
  const addressableArea = getAddressableAreaFromSlotId(
    slotName,
    deckDef
  ) as AddressableArea | null
  const cutoutIdForSlotName =
    addressableArea != null
      ? getCutoutIdForAddressableArea(
          addressableArea.id,
          deckDef.cutoutFixtures
        )
      : null

  return cutoutIdForSlotName
}

export function getFixtureGroupForCutoutFixture(
  cutoutFixtureId: CutoutFixtureId,
  cutoutFixtures: CutoutFixture[]
): CutoutFixtureGroup {
  return (
    cutoutFixtures.find(cf => cf.id === cutoutFixtureId)?.fixtureGroup ?? {}
  )
}

export function getCutoutIdForAddressableArea(
  addressableArea: AddressableAreaName,
  cutoutFixtures: CutoutFixture[]
): CutoutId | null {
  return cutoutFixtures.reduce<CutoutId | null>((acc, cutoutFixture) => {
    const [cutoutId] =
      Object.entries(cutoutFixture.providesAddressableAreas).find(
        ([_cutoutId, providedAAs]) => providedAAs.includes(addressableArea)
      ) ?? []
    return (cutoutId as CutoutId) ?? acc
  }, null)
}

export function getSimplestFixtureForAddressableAreas(
  cutoutId: CutoutId,
  requiredAddressableAreas: AddressableAreaName[],
  allCutoutFixtures: CutoutFixture[]
): CutoutFixture | null {
  const cutoutFixturesForCutoutId = getCutoutFixturesForCutoutId(
    cutoutId,
    allCutoutFixtures
  )
  const nextCompatibleCutoutFixtures = getCutoutFixturesForAddressableAreas(
    requiredAddressableAreas,
    cutoutFixturesForCutoutId
  )
  if (nextCompatibleCutoutFixtures.length > 1) {
    const mainFixture = getMainFixtureIdForAA(
      nextCompatibleCutoutFixtures.map(cf => cf.id),
      requiredAddressableAreas,
      cutoutId
    )
    return (
      nextCompatibleCutoutFixtures.find(cf => cf.id === mainFixture) ?? null
    )
  } else {
    return nextCompatibleCutoutFixtures?.[0] ?? null
  }
}
