import { MODULE_ICON_NAME_BY_TYPE, RobotInfoLabel } from '@opentrons/components'
import {
  FLEX_ROBOT_TYPE,
  getAddressableAreaNamesFromLoadedModule,
  getDeckDefFromRobotType,
  getIsTiprack,
  getSlotDisplayNameFromAAWithFakes,
  VACUUM_MODULE_DOCK_A4_ADDRESSABLE_AREA,
} from '@opentrons/shared-data'
import {
  FAKE_HOPPER_LOCATION_MAP,
  HOPPER_FAKE_LOCATIONS,
} from '@opentrons/step-generation'

import { ModuleContainer } from '../ModuleContainer'
import { LabwareSlot } from '../SecondWindow/LabwareSlot'
import { TipDisposalSlot } from '../SecondWindow/TipDisposalSlot'
import { TipPickupSlot } from '../SecondWindow/TipPickupSlot'
import { getLabwareStackForSlot } from '../utils/getLabwareStackForSlot'
import styles from './slotdetails.module.css'
import { SlotDetailsEmptyState } from './SlotDetailsEmptyState'

import type { ReactNode } from 'react'
import type {
  AddressableAreaName,
  Liquid,
  LoadLabwareRunTimeCommand,
  ProtocolAnalysisOutput,
} from '@opentrons/shared-data'
import type {
  HopperLocationMapKey,
  InvariantContext,
  RobotState,
} from '@opentrons/step-generation'
import type { LabwareEntityExtended } from '../DeckView'

interface SlotDetailsProps {
  slotId: string
  offDeckLabwareId?: string | null
  robotState: RobotState
  invariantContext: InvariantContext
  analysis: ProtocolAnalysisOutput
  liquids: Liquid[]
}
export function SlotDetails(props: SlotDetailsProps): ReactNode {
  const {
    slotId,
    offDeckLabwareId,
    robotState,
    invariantContext,
    analysis,
    liquids,
  } = props
  const { labware, modules } = robotState
  const {
    labwareEntities,
    trashBinEntities,
    wasteChuteEntities,
    moduleEntities,
  } = invariantContext
  const { commands } = analysis
  const loadLabwareCommands = commands.filter(
    command => command.commandType === 'loadLabware'
  )
  const stackOfLabwareOnSlot = getLabwareStackForSlot(
    labware,
    slotId,
    slotId === 'offDeck' ? offDeckLabwareId : undefined
  )
  const isHopperSlot = HOPPER_FAKE_LOCATIONS.includes(slotId)
  const mappedSlot = isHopperSlot
    ? FAKE_HOPPER_LOCATION_MAP[slotId as HopperLocationMapKey]
    : slotId
  const deckDef = getDeckDefFromRobotType(analysis.robotType ?? FLEX_ROBOT_TYPE)
  const moduleOnSlot =
    Object.entries(modules).find(([, module]) => module.slot === mappedSlot) ??
    Object.entries(modules).find(([id, module]) => {
      const model = moduleEntities[id]?.model
      if (model == null) {
        return false
      }
      return getAddressableAreaNamesFromLoadedModule(
        model,
        module.slot,
        deckDef
      ).includes(slotId as AddressableAreaName)
    })
  const moduleDisplaySlot =
    slotId === VACUUM_MODULE_DOCK_A4_ADDRESSABLE_AREA
      ? getSlotDisplayNameFromAAWithFakes(
          VACUUM_MODULE_DOCK_A4_ADDRESSABLE_AREA
        )
      : mappedSlot
  const labwareEntitiesExtended = Object.entries(labwareEntities).reduce(
    (acc: Record<string, LabwareEntityExtended>, [key, entity]) => {
      const matchingCommand =
        loadLabwareCommands.find(
          (command): command is LoadLabwareRunTimeCommand =>
            command.result?.labwareId === entity.id
        ) ?? null
      acc[key] = {
        ...entity,
        nickName: matchingCommand?.params?.displayName ?? null,
      }
      return acc
    },
    {}
  )

  const topMostLabwareOnSlot =
    stackOfLabwareOnSlot?.length > 1 ? stackOfLabwareOnSlot[0] : null
  const isTopmostLabwareATiprack =
    topMostLabwareOnSlot != null &&
    getIsTiprack(labwareEntities[topMostLabwareOnSlot].def)
  const isTrashOnSlot =
    Object.values(trashBinEntities).some(
      trash => trash.location.split('cutout')[1] === slotId
    ) || slotId === 'fixedTrash'
  const isWasteChuteOnSlot = Object.values(wasteChuteEntities).some(
    wasteChute => wasteChute.location.split('cutout')[1] === slotId
  )

  let disposalType: 'wasteChute' | 'trash' | null = null

  if (isWasteChuteOnSlot) {
    disposalType = 'wasteChute'
  } else if (isTrashOnSlot) {
    disposalType = 'trash'
  }

  const isSlotEmpty =
    moduleOnSlot == null && topMostLabwareOnSlot == null && disposalType == null

  const getLabwareType = (): 'tiprack' | 'labware' | null => {
    if (topMostLabwareOnSlot == null) {
      return null
    }
    if (isTopmostLabwareATiprack === true) {
      return 'tiprack'
    }
    return 'labware'
  }

  const renderLabwareContent = (): JSX.Element | null => {
    const labwareType = getLabwareType()
    if (topMostLabwareOnSlot == null) {
      return null
    }
    switch (labwareType) {
      case 'tiprack':
        return (
          <TipPickupSlot
            tiprackEntity={labwareEntitiesExtended[topMostLabwareOnSlot]}
            robotState={robotState}
          />
        )
      case 'labware':
        return (
          <LabwareSlot
            topLabwareOnSlotId={topMostLabwareOnSlot}
            labwareEntities={labwareEntities}
            commands={commands}
            liquids={liquids}
            robotState={robotState}
            moduleEntities={moduleEntities}
          />
        )
      default:
        return null
    }
  }

  if (isSlotEmpty) {
    return (
      <div className={styles.slot_detail_container}>
        <SlotDetailsEmptyState slotId={slotId} />
      </div>
    )
  }

  return (
    <div className={styles.slot_container}>
      <div className={styles.slot_details}>
        {renderLabwareContent()}
        {disposalType != null ? (
          <TipDisposalSlot
            robotState={robotState}
            disposalType={disposalType}
          />
        ) : null}
        {moduleOnSlot != null ? (
          <>
            {topMostLabwareOnSlot == null ? (
              <div className={styles.slot_info_container}>
                <RobotInfoLabel deckLabel={moduleDisplaySlot} />
                <RobotInfoLabel
                  iconName={
                    MODULE_ICON_NAME_BY_TYPE[
                      moduleEntities[moduleOnSlot[0]].type
                    ]
                  }
                />
              </div>
            ) : null}
            <ModuleContainer
              moduleId={moduleOnSlot[0]}
              moduleEntities={moduleEntities}
              moduleRobotState={modules}
              slotId={moduleDisplaySlot}
            />
          </>
        ) : null}
      </div>
    </div>
  )
}
