import { customSVGLoadNames, LabwareAdapter } from './LabwareAdapter'
import {
  FilledWells,
  StaticLabware,
  StrokedWells,
  StyledWells,
  WellLabels,
} from './labwareInternals'

import type { CSSProperties, ReactNode, RefObject } from 'react'
import type { LabwareDefinition } from '@opentrons/shared-data'
import type { LabwareAdapterLoadName } from './LabwareAdapter'
import type { TipType, WellType } from './labwareInternals/types'
import type {
  HighlightedWellLabels,
  WELL_LABEL_OPTIONS,
  WellFillByName,
  WellGroup,
  WellMouseEvent,
  WellStrokeByName,
} from './labwareInternals/Wells'

export type WellLabelOption = keyof typeof WELL_LABEL_OPTIONS

export interface LabwareRenderProps {
  /**
   * Labware definition to render.
   *
   * The origin of the labware will be at the SVG origin. Beware that what
   * "the origin of the labware" corresponds to, physically, is not consistent across
   * labware. e.g. do not assume that it's always the labware's front-left corner.
   *
   * To render a labware on its own, use the `getLabwareViewBox()` util from
   * shared-data to compute the SVG's viewBox around that origin.
   *
   * To render a labware aligned to something like a deck slot or module, wrap this
   * component in an SVG transform. Use a util like shared-data's
   * `getDeckSlotOriginToLabwareOrigin()` to compute it.
   */
  definition: LabwareDefinition
  /** option to show well labels inside or outside of labware outline */
  wellLabelOption?: WellLabelOption
  /** wells to highlight */
  highlightedWells?: WellGroup | null
  /** option for none highlighted wells to be disabled */
  disabledWells?: WellGroup[]
  missingTips?: WellGroup | null
  /** color to render well labels */
  wellLabelColor?: string
  /** option to highlight well labels with specified color */
  highlightedWellLabels?: HighlightedWellLabels
  selectedWells?: WellGroup | null
  /** CSS color to fill specified wells */
  wellFill?: WellFillByName
  /** CSS color to stroke specified wells */
  wellStroke?: WellStrokeByName
  /** CSS color to stroke the labware outline */
  labwareStroke?: CSSProperties['stroke']
  /** adds thicker blue border with blur to labware */
  highlight?: boolean
  /** adds a drop shadow to the highlight border */
  highlightShadow?: boolean
  /** Optional callback, called with WellMouseEvent args onMouseEnter */
  onMouseEnterWell?: (e: WellMouseEvent) => unknown
  /** Optional callback, called with WellMouseEvent args onMouseLeave */
  onMouseLeaveWell?: (e: WellMouseEvent) => unknown
  gRef?: RefObject<SVGGElement>
  onLabwareClick?: () => void
  showBorder?: boolean
  strokeColor?: string
  statusByWellName?: Record<string, TipType | WellType>
  handleClickWell?: (wellName: string) => void
  selectedTipsByIndex?: Record<string, number>
  fill?: CSSProperties['fill']
}

export const LabwareRender = (props: LabwareRenderProps): ReactNode => {
  const {
    gRef,
    definition,
    onLabwareClick,
    highlight,
    highlightShadow,
    showBorder,
    onMouseEnterWell,
    onMouseLeaveWell,
    wellStroke,
    wellFill,
    strokeColor,
    wellLabelOption,
    wellLabelColor,
    highlightedWellLabels,
    selectedWells,
    missingTips,
    statusByWellName,
    handleClickWell,
    selectedTipsByIndex,
    disabledWells,
    highlightedWells,
    fill,
    labwareStroke,
  } = props

  const labwareLoadName = definition.parameters.loadName
  const isNeedingCustomSVG = customSVGLoadNames.includes(labwareLoadName)
  const isLid = definition.allowedRoles?.includes('lid')

  if (isNeedingCustomSVG || isLid) {
    const lidDimensions =
      'dimensions' in definition ? definition.dimensions : null

    return (
      <g ref={gRef} onClick={onLabwareClick}>
        <LabwareAdapter
          labwareLoadName={labwareLoadName as LabwareAdapterLoadName}
          definition={definition}
          highlight={highlight}
          highlightShadow={highlightShadow}
          isLid={isLid}
          lidDimensions={lidDimensions}
        />
      </g>
    )
  }
  return (
    <g ref={gRef}>
      <StaticLabware
        showBorder={showBorder}
        definition={definition}
        onMouseEnterWell={onMouseEnterWell}
        onMouseLeaveWell={onMouseLeaveWell}
        onLabwareClick={onLabwareClick}
        highlight={highlight}
        highlightShadow={highlightShadow}
        wellStroke={wellStroke}
        statusByWellName={statusByWellName}
        handleClickWell={handleClickWell}
        selectedTipsByIndex={selectedTipsByIndex}
        fill={fill}
        borderStroke={labwareStroke}
      />
      {wellStroke != null ? (
        <StrokedWells definition={definition} strokeByWell={wellStroke} />
      ) : null}
      {wellFill != null ? (
        <FilledWells
          definition={definition}
          fillByWell={wellFill}
          strokeColor={strokeColor}
        />
      ) : null}
      {disabledWells != null
        ? disabledWells.map((well, index) => (
            <StyledWells
              key={index}
              wellContents="disabledWell"
              definition={definition}
              wells={well}
            />
          ))
        : null}
      {highlightedWells != null ? (
        <StyledWells
          wellContents="highlightedWell"
          definition={definition}
          wells={highlightedWells}
        />
      ) : null}
      {selectedWells != null ? (
        <StyledWells
          wellContents="selectedWell"
          definition={definition}
          wells={selectedWells}
        />
      ) : null}
      {missingTips != null ? (
        <StyledWells
          wellContents="tipMissing"
          definition={definition}
          wells={missingTips}
        />
      ) : null}
      {wellLabelOption != null &&
      definition.metadata.displayCategory !== 'adapter' ? (
        <WellLabels
          definition={definition}
          wellLabelOption={wellLabelOption}
          wellLabelColor={wellLabelColor}
          highlightedWellLabels={highlightedWellLabels}
        />
      ) : null}
    </g>
  )
}
