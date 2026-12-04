import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import {
  COLORS,
  Divider,
  LabwareRender,
  MODULE_ICON_NAME_BY_TYPE,
  RobotCoordsForeignObject,
  RobotInfoLabel,
  RobotWorkSpace,
  StyledText,
  Tag,
} from '@opentrons/components'
import {
  getLabwareViewBox,
  getModuleDisplayName,
  VACUUM_MODULE_DOCK_A4_ADDRESSABLE_AREA,
  VACUUM_MODULE_TYPE,
} from '@opentrons/shared-data'
import {
  getSlotInLocationStack,
  HOPPER_STACKER_LOCATION,
  wellFillFromWellContents,
} from '@opentrons/step-generation'

import { getAllWellContentsAtFrame } from '../../utils/getAllWellContentsAtFrame'
import { WellTooltip } from '../../WellTooltip'
import styles from './labwareslot.module.css'

import type { ReactNode } from 'react'
import type { WellGroup } from '@opentrons/components'
import type { Liquid, RunTimeCommand } from '@opentrons/shared-data'
import type {
  FlexStackerModuleState,
  LabwareEntities,
  ModuleEntities,
  RobotState,
} from '@opentrons/step-generation'

interface LabwareSlotContainerProps {
  topLabwareOnSlotId: string
  labwareEntities: LabwareEntities
  commands: RunTimeCommand[]
  liquids: Liquid[]
  robotState: RobotState
  moduleEntities: ModuleEntities
}
export function LabwareSlot(props: LabwareSlotContainerProps): ReactNode {
  const {
    topLabwareOnSlotId,
    labwareEntities,
    commands,
    liquids,
    robotState,
    moduleEntities,
  } = props
  const { labware, pipettes, liquidState, modules } = robotState
  const { stack } = labware[topLabwareOnSlotId]
  const stackModuleIds = stack.filter(
    item => item !== topLabwareOnSlotId && moduleEntities[item] != null
  )
  // labware loaded on the vacuum dock has no module id in its stack
  // FIXME: remove this special case once getResultingTimelineFrameFromRunCommands
  // (step-generation) builds the same dock stack as moveLabware:
  // [..., VACUUM_DOCK_LOCATION, vacuumModuleId, VACUUM_MODULE_DOCK_A4_ADDRESSABLE_AREA]
  const moduleStackItems =
    stackModuleIds.length === 0 &&
    stack.includes(VACUUM_MODULE_DOCK_A4_ADDRESSABLE_AREA)
      ? Object.keys(moduleEntities).filter(
          id => moduleEntities[id].type === VACUUM_MODULE_TYPE
        )
      : stackModuleIds
  const { t } = useTranslation('protocol_visualization')
  const [hoveredWellName, setHoveredWellName] = useState<string | null>(null)
  const pipetteTemporalProperties = Object.entries(pipettes).find(
    ([_, pipette]) => pipette.entityId === topLabwareOnSlotId
  )
  const isOnHopper = labware[topLabwareOnSlotId].stack.includes(
    HOPPER_STACKER_LOCATION
  )
  const slot = getSlotInLocationStack(labware[topLabwareOnSlotId].stack)
  const matchingStacker = isOnHopper
    ? Object.values(modules).find(module => module.slot === slot)
    : null
  const stackerModuleState =
    matchingStacker != null
      ? (matchingStacker.moduleState as FlexStackerModuleState)
      : null
  const hopperGroups =
    stackerModuleState != null ? stackerModuleState.labwareInHopper : null
  const isTopLabwareLid =
    labwareEntities[topLabwareOnSlotId].def.allowedRoles?.includes('lid')
  const topLabwareStack = labware[topLabwareOnSlotId].stack
  const labwareIdUnderLid = topLabwareStack.find(
    id =>
      id !== topLabwareOnSlotId &&
      labware[id] != null &&
      labwareEntities[id]?.def.allowedRoles?.includes('lid') !== true
  )
  const hasRenderableWellsUnderLid =
    labwareIdUnderLid != null
      ? Object.keys(labwareEntities[labwareIdUnderLid].def.wells).length > 0
      : false
  const adjustedTopLabwareId =
    isTopLabwareLid && hasRenderableWellsUnderLid
      ? (labwareIdUnderLid ?? topLabwareOnSlotId)
      : topLabwareOnSlotId
  const labwareLoadCommand = Object.values(commands).find(
    command =>
      command.result != null &&
      'labwareId' in command.result &&
      (command.result.labwareId === topLabwareOnSlotId ||
        command.result.labwareId === adjustedTopLabwareId)
  )
  const { params: labwareLoadCommandParams } = labwareLoadCommand ?? {}
  const labwareNickname: string | null =
    labwareLoadCommandParams != null &&
    'displayName' in labwareLoadCommandParams
      ? labwareLoadCommandParams.displayName
      : null
  const labwareDef = labwareEntities[adjustedTopLabwareId].def
  const labwareDisplayName = labwareDef.metadata.displayName

  const liquidDisplayColors = Object.fromEntries(
    liquids.map(({ id, displayColor }) => [id, displayColor ?? COLORS.grey40])
  )
  const allWellContentsForActiveItem = getAllWellContentsAtFrame(
    liquidState,
    labwareDef
  )
  const wellContents =
    allWellContentsForActiveItem != null
      ? allWellContentsForActiveItem[adjustedTopLabwareId]
      : null

  const wellFill = wellFillFromWellContents(wellContents, liquidDisplayColors)
  const activeWellName =
    pipetteTemporalProperties != null
      ? pipetteTemporalProperties[1].wellName
      : null
  const wellGroup: WellGroup | null =
    activeWellName != null && labwareDef.wells[activeWellName] != null
      ? {
          [activeWellName]: null,
        }
      : null
  const hoveredWellGroup: WellGroup | null =
    hoveredWellName != null && labwareDef.wells[hoveredWellName] != null
      ? {
          [hoveredWellName]: null,
        }
      : null

  const labwareViewBox = getLabwareViewBox(labwareDef)
  const ingredNames = liquids.reduce(
    (acc: Record<string, string | null>, { id, displayName }) => {
      acc[id] = displayName
      return acc
    },
    {}
  )
  const topLabwareURI = labwareEntities[topLabwareOnSlotId].labwareDefURI
  // the robot state stack can list a parent labware more than once; dedupe
  // so each labware is counted and rendered once
  // FIXME: remove this dedupe once getResultingTimelineFrameFromRunCommands
  // stops pushing the parent labwareId before spreading its stack,
  // which already starts with that id
  const uniqueStack = [...new Set(labware[topLabwareOnSlotId].stack)]
  const sameLabwareCount = uniqueStack.filter(
    id => labwareEntities[id]?.labwareDefURI === topLabwareURI
  ).length
  const quantity = hopperGroups != null ? hopperGroups.length : sameLabwareCount

  const belowTopLabwareIds = uniqueStack.filter(
    id =>
      id !== topLabwareOnSlotId &&
      id !== adjustedTopLabwareId &&
      labwareEntities[id] != null &&
      labwareEntities[id].labwareDefURI !== topLabwareURI
  )
  const hasStackedLabware = stack.some(
    item => item !== topLabwareOnSlotId && labware[item] != null
  )
  const showStackedBadge = hasStackedLabware || quantity > 1
  // Match the pre-change visual size and the ANSI-plate corner inset from
  // x=235/y=155 (scale 0.5 → ~10mm from right, ~8mm from back). Anchor to
  // each labware's viewBox so shorter lids keep that same relative corner.
  const stackedBadgeScale = 0.5
  const stackedBadgeInsetXMm = 10
  const stackedBadgeInsetYMm = 8
  const stackedBadgeViewBoxPadMm = 12
  const stackedBadgeX =
    (labwareViewBox.maxX - stackedBadgeInsetXMm) / stackedBadgeScale
  const stackedBadgeY =
    (labwareViewBox.maxY - stackedBadgeInsetYMm) / stackedBadgeScale
  const viewBoxWidth =
    labwareViewBox.xDimension +
    (showStackedBadge ? stackedBadgeViewBoxPadMm : 0)
  const viewBoxHeight =
    labwareViewBox.yDimension +
    (showStackedBadge ? stackedBadgeViewBoxPadMm : 0)

  return (
    <div className={styles.container}>
      <div className={styles.header_stack}>
        <div className={styles.header_container}>
          <div className={styles.labware_summary}>
            {moduleStackItems.map(item => (
              <div key={item} className={styles.module_summary}>
                <RobotInfoLabel
                  iconName={MODULE_ICON_NAME_BY_TYPE[moduleEntities[item].type]}
                />
                <StyledText desktopStyle="bodyDefaultSemiBold">
                  {getModuleDisplayName(moduleEntities[item].model)}
                </StyledText>
              </div>
            ))}
            {labwareNickname != null && (
              <StyledText desktopStyle="bodyDefaultSemiBold">
                {labwareNickname}
              </StyledText>
            )}
            <StyledText desktopStyle="bodyDefaultRegular" color={COLORS.grey60}>
              {labwareDisplayName}
            </StyledText>
          </div>
          {showStackedBadge ? (
            <div className={styles.tag_container}>
              <Tag text={t('quantity', { quantity })} type="default" />
            </div>
          ) : null}
        </div>
        {belowTopLabwareIds.map(labwareId => (
          <div key={labwareId} className={styles.stacked_labware_item}>
            <Divider className={styles.full_width_divider} />
            <StyledText desktopStyle="bodyDefaultSemiBold">
              {labwareEntities[labwareId].def.metadata.displayName}
            </StyledText>
          </div>
        ))}
      </div>
      <div className={styles.body_container}>
        <WellTooltip
          ingredNames={ingredNames}
          liquidDisplayColors={liquidDisplayColors}
        >
          {({ makeHandleMouseEnterWell, handleMouseLeaveWell }) => (
            <div className={styles.labware_render_container}>
              <RobotWorkSpace
                key={topLabwareOnSlotId}
                viewBox={`${labwareViewBox.minX} ${labwareViewBox.minY} ${viewBoxWidth} ${viewBoxHeight}`}
              >
                {() => (
                  <>
                    <g>
                      <LabwareRender
                        definition={labwareDef}
                        positioningMode="passThrough"
                        wellFill={wellFill}
                        highlightedWells={hoveredWellGroup}
                        selectedWells={wellGroup}
                        onMouseLeaveWell={mouseEventArgs => {
                          setHoveredWellName(null)
                          handleMouseLeaveWell(mouseEventArgs)
                          handleMouseLeaveWell(mouseEventArgs.event)
                        }}
                        onMouseEnterWell={({ wellName, event }) => {
                          setHoveredWellName(wellName)
                          if (wellContents != null) {
                            makeHandleMouseEnterWell(
                              wellName,
                              wellContents[wellName]?.ingreds ?? {}
                            )(event)
                          }
                        }}
                      />
                    </g>
                    {showStackedBadge ? (
                      <g transform={`scale(${stackedBadgeScale})`}>
                        <RobotCoordsForeignObject
                          width="1.5rem"
                          height="1.25rem"
                          x={stackedBadgeX}
                          y={stackedBadgeY}
                        >
                          <RobotInfoLabel
                            height="1rem"
                            svgSize="0.875rem"
                            highlight
                            iconName="stacked"
                          />
                        </RobotCoordsForeignObject>
                      </g>
                    ) : null}
                  </>
                )}
              </RobotWorkSpace>
              {showStackedBadge ? (
                <div className={styles.labware_text_align}>
                  <StyledText
                    desktopStyle="captionRegular"
                    color={COLORS.grey60}
                  >
                    {t('top_labware_in_stack')}
                  </StyledText>
                </div>
              ) : null}
            </div>
          )}
        </WellTooltip>
      </div>
    </div>
  )
}
