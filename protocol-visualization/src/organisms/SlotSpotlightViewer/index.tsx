import { useTranslation } from 'react-i18next'

import {
  ModelessModal,
  MODULE_ICON_NAME_BY_TYPE,
  RobotInfoLabel,
  StyledText,
} from '@opentrons/components'
import {
  VACUUM_MODULE_DOCK_A4_ADDRESSABLE_AREA,
  VACUUM_MODULE_TYPE,
} from '@opentrons/shared-data'
import {
  FAKE_HOPPER_LOCATION_MAP,
  getModuleLocationSlot,
  HOPPER_FAKE_LOCATIONS,
} from '@opentrons/step-generation'

import { SlotDetails } from '../SlotDetails'
import styles from './slotspotlightviewer.module.css'

import type { ReactNode } from 'react'
import type { Liquid, ProtocolAnalysisOutput } from '@opentrons/shared-data'
import type {
  HopperLocationMapKey,
  InvariantContext,
  RobotState,
} from '@opentrons/step-generation'
import type { AppType } from '../../types'

// Note: use the desktop app's sizes.
// TODO: size this web modal to content as part of the OAI work.
const DEFAULT_WIDTH_PX = 500
const DEFAULT_HEIGHT_PX = 464

const HEADER_ID = 'slot-spotlight-header'

interface SlotSpotlightViewerProps {
  appType: AppType
  slotId: string
  robotState: RobotState
  invariantContext: InvariantContext
  analysis: ProtocolAnalysisOutput
  liquids: Liquid[]
  onClose: () => void
}

export function SlotSpotlightViewer(
  props: SlotSpotlightViewerProps
): ReactNode | null {
  const {
    appType,
    slotId,
    robotState,
    invariantContext,
    analysis,
    liquids,
    onClose,
  } = props
  const { t } = useTranslation('protocol_visualization')

  if (appType === 'desktop') {
    return null
  }

  let deckLabel = getModuleLocationSlot(slotId)
  if (HOPPER_FAKE_LOCATIONS.includes(slotId)) {
    deckLabel = FAKE_HOPPER_LOCATION_MAP[slotId as HopperLocationMapKey]
  }

  // FIXME: remove this special case once getResultingTimelineFrameFromRunCommands builds
  // the same dock stack as moveLabware.
  // The vacuum module sits on A3 but its dock is shown as A4
  const isVacuumDock = slotId === VACUUM_MODULE_DOCK_A4_ADDRESSABLE_AREA
  const moduleOnSlot = Object.entries(robotState.modules).find(
    ([id, module]) =>
      module.slot === deckLabel ||
      (isVacuumDock &&
        invariantContext.moduleEntities[id]?.type === VACUUM_MODULE_TYPE)
  )
  const moduleType =
    moduleOnSlot != null
      ? invariantContext.moduleEntities[moduleOnSlot[0]]?.type
      : null

  return (
    <ModelessModal
      header={
        <div className={styles.header} id={HEADER_ID}>
          <RobotInfoLabel deckLabel={deckLabel} />
          {moduleType != null ? (
            <RobotInfoLabel iconName={MODULE_ICON_NAME_BY_TYPE[moduleType]} />
          ) : null}
          <StyledText desktopStyle="bodyLargeSemiBold">
            {t('slot_spotlight')}
          </StyledText>
        </div>
      }
      aria-labelledby={HEADER_ID}
      aria-label={t('close_slot_spotlight')}
      onClose={onClose}
      defaultWidth={DEFAULT_WIDTH_PX}
      defaultHeight={DEFAULT_HEIGHT_PX}
    >
      <SlotDetails
        slotId={slotId}
        robotState={robotState}
        invariantContext={invariantContext}
        analysis={analysis}
        liquids={liquids}
      />
    </ModelessModal>
  )
}
