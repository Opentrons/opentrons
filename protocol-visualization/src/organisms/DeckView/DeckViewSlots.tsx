import { COLORS } from '@opentrons/components'
import {
  getPositionFromSlotId,
  getSlotDisplayNameFromAAWithFakes,
  isAddressableAreaStandardSlot,
  VACUUM_MODULE_DOCK_A4_ADDRESSABLE_AREA,
  VACUUM_MODULE_TYPE,
} from '@opentrons/shared-data'

import { getSlotIsEmpty } from '../utils/getSlotIsEmpty'
import { getStagingAreaAddressableAreas } from '../utils/getStagingAreaAddressableAreas'
import { DeckViewOverlay } from './DeckViewOverlay'

import type { Dispatch, ReactNode, SetStateAction } from 'react'
import type {
  CutoutId,
  DeckDefinition,
  RobotType,
} from '@opentrons/shared-data'
import type { InvariantContext, RobotState } from '@opentrons/step-generation'

interface DeckViewSlotsProps {
  deckDef: DeckDefinition
  robotType: RobotType
  setSelectedSlot: Dispatch<SetStateAction<string | null>>
  setHoveredSlot: Dispatch<SetStateAction<string | null>>
  hoveredSlot: string | null
  robotState: RobotState
  invariantContext: InvariantContext
  stagingAreaCutoutIds: CutoutId[]
  slotIdsBlockedBySpanning: string[]
}

export function DeckViewSlots(props: DeckViewSlotsProps): ReactNode {
  const {
    deckDef,
    robotType,
    setSelectedSlot,
    setHoveredSlot,
    hoveredSlot,
    robotState,
    invariantContext,
    stagingAreaCutoutIds,
    slotIdsBlockedBySpanning,
  } = props
  const { moduleEntities } = invariantContext
  const hasVacuumModule = Object.values(moduleEntities).some(
    entity => entity.type === VACUUM_MODULE_TYPE
  )
  return (
    <>
      {deckDef.locations.addressableAreas.reduce<JSX.Element[]>(
        (acc, addressableArea) => {
          const stagingAreaAddressableAreas =
            getStagingAreaAddressableAreas(stagingAreaCutoutIds)
          const addressableAreas =
            isAddressableAreaStandardSlot(addressableArea.id, deckDef) ||
            stagingAreaAddressableAreas.includes(addressableArea.id)
          const slotPosition = getPositionFromSlotId(
            addressableArea.id,
            deckDef
          )
          // Same pattern as hopperA4: empty A4 under vacuum uses the real dock AA as click id.
          const slotId =
            addressableArea.id ===
              getSlotDisplayNameFromAAWithFakes(
                VACUUM_MODULE_DOCK_A4_ADDRESSABLE_AREA
              ) && hasVacuumModule
              ? VACUUM_MODULE_DOCK_A4_ADDRESSABLE_AREA
              : addressableArea.id
          if (
            addressableArea.id === 'fixedTrash' ||
            (addressableAreas &&
              !slotIdsBlockedBySpanning.includes(addressableArea.id) &&
              getSlotIsEmpty(robotState, addressableArea.id))
          ) {
            return [
              ...acc,
              <DeckViewOverlay
                key={`${addressableArea.id}_hoveredSlot_labware`}
                slotId={slotId}
                slotPosition={slotPosition}
                slotFillColor={COLORS.purple50}
                robotType={robotType}
                invariantContext={invariantContext}
                robotState={robotState}
                setSelectedSlot={setSelectedSlot}
                setHoveredSlot={setHoveredSlot}
                hover={hoveredSlot}
              />,
            ]
          }
          return acc
        },
        []
      )}
    </>
  )
}
