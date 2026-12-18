import { Suspense, lazy, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { ResizableContainer } from '@opentrons/components'
import {
  FLEX_ROBOT_TYPE,
  THERMOCYCLER_MODULE_TYPE,
} from '@opentrons/shared-data'
import {
  constructInvariantContextFromAnalysis,
  getResultingTimelineFrameFromRunCommands,
} from '@opentrons/step-generation'

import { PlayBackControls } from '../../molecules/PlayBackControls'
import { CommandSteps } from '../CommandSteps'
import { DeckView } from '../DeckView'
import { SlotSpotlightViewer } from '../SlotSpotlightViewer'
import { StepDetailContainer } from '../StepDetailContainer'
import styles from './visualizercontainer.module.css'

import type { ReactNode } from 'react'
import type { ProtocolAnalysisOutput } from '@opentrons/shared-data'
import type { AppType, GroupedCommands } from '../../types'
import type { Visualizer3DProps } from '../Deck3D/contract'

// The 3D scene pulls in three.js. Load it only when the user opens 3D mode.
const Deck3DView = lazy(async () => {
  const module = await import('../Deck3D')
  return { default: module.Deck3DView }
})

type ViewMode = '2d' | '3d'

const INITIAL_MILLISECONDS_PER_FRAME = 1000
const INITIAL_WIDTH_PX = 230
const MIN_LEFT_COLUMN_WIDTH_PX = 148
const MIN_RIGHT_COLUMN_WIDTH_PX = 172
const MAX_COLUMN_WIDTH_PX = 600

interface ProtocolVisualizationProps {
  analysis: ProtocolAnalysisOutput
  groupedCommands: GroupedCommands | null
  protocolDisplayName?: string
  appType: AppType
  /**
   * Replaces the built-in 3D view. Receives the same props as `Deck3DView`
   * (see `Visualizer3DProps`). Omit it to use the built-in view.
   */
  renderDeck3D?: (props: Visualizer3DProps) => ReactNode
}

export function ProtocolVisualization(
  props: ProtocolVisualizationProps
): ReactNode {
  const { t } = useTranslation('protocol_visualization')
  const { groupedCommands, analysis, appType, renderDeck3D } = props
  const createdDate = new Date(analysis.createdAt)
  const { commands, robotType, liquids } = analysis
  const [isPlaying, setIsPlaying] = useState<boolean>(false)
  const [selectedSlot, setSelectedSlot] = useState<string | null>(null)
  const [viewMode, setViewMode] = useState<ViewMode>('2d')
  const is3dAvailable = robotType === FLEX_ROBOT_TYPE
  const is3dActive = viewMode === '3d' && is3dAvailable
  const [milliSecondsPerFrame, setMilliSecondsPerFrame] = useState<number>(
    INITIAL_MILLISECONDS_PER_FRAME
  )

  const [selectedCommandId, setSelectedCommand] = useState<string | null>(null)
  const [showStepDetails, setShowStepDetails] = useState<boolean>(
    appType !== 'web'
  )

  // temporarily filter out loadCommands and home commands for the PV MVP
  const filteredCommands = commands.filter(
    command =>
      !command.commandType.includes('load') && command.commandType !== 'home'
  )

  const selectedCommandIndex = commands.findIndex(
    command => command.id === selectedCommandId
  )
  const filteredSelectedCommandIndex = filteredCommands.findIndex(
    command => command.id === selectedCommandId
  )

  const currentCommandsSlice = commands.slice(0, selectedCommandIndex + 1)
  const invariantContextFromAnalysis = constructInvariantContextFromAnalysis(
    analysis,
    analysis.config,
    createdDate
  )
  const { frame, invariantContext } = getResultingTimelineFrameFromRunCommands(
    currentCommandsSlice,
    invariantContextFromAnalysis
  )
  const handlePlayPause = (): void => {
    setIsPlaying(prev => !prev)
  }

  const { robotState } = frame
  const selectedRunTimeCommand = commands.find(
    command => command.id === selectedCommandId
  )

  useEffect(() => {
    if (selectedCommandId != null) return
    const initialId = filteredCommands[0]?.id ?? commands[0]?.id ?? null
    setSelectedCommand(initialId)
  }, [selectedCommandId, filteredCommands, commands])

  // The step after the current one, wrapping to the start. The 3D view calls this
  // when a step's motion ends, so its timing follows the real motion.
  const advanceToNextStep = (): void => {
    setSelectedCommand(prevId => {
      const currentIndex = filteredCommands.findIndex(cmd => cmd.id === prevId)
      const nextIndex =
        currentIndex >= 0 && currentIndex < filteredCommands.length - 1
          ? currentIndex + 1
          : 0
      return filteredCommands[nextIndex]?.id ?? null
    })
  }

  useEffect(() => {
    // In 3D, the scene drives playback through onStepAdvance.
    if (!isPlaying || is3dActive) return
    if (filteredCommands.length === 0) return

    const intervalId = setInterval(() => {
      advanceToNextStep()
    }, milliSecondsPerFrame)

    return () => {
      clearInterval(intervalId)
    }
    // advanceToNextStep only reads filteredCommands, which is listed below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isPlaying, filteredCommands, milliSecondsPerFrame, is3dActive])

  const isThermocyclerAttached = Object.keys(robotState.modules).some(
    id => invariantContext.moduleEntities[id].type === THERMOCYCLER_MODULE_TYPE
  )

  const clamp = (n: number, min: number, max: number): number =>
    Math.min(max, Math.max(min, n))
  let percentComplete = 0

  if (filteredSelectedCommandIndex == null) {
    percentComplete = 0
  } else if (filteredCommands.length <= 1) {
    percentComplete = 100
  } else {
    percentComplete = clamp(
      (filteredSelectedCommandIndex / (filteredCommands.length - 1)) * 100,
      0,
      100
    )
  }

  const thermocyclerSlots = ['A1', '8', '10', '11']

  useEffect(
    () => {
      if (
        isThermocyclerAttached &&
        selectedSlot != null &&
        thermocyclerSlots.includes(selectedSlot)
      ) {
        if (robotType === FLEX_ROBOT_TYPE) {
          setSelectedSlot('B1')
        } else {
          setSelectedSlot('7')
        }
      }
    },
    // FIXME(2026-03-03): Supply all missing dependencies, if it's safe. If it's unsafe, explain why.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [isThermocyclerAttached, selectedSlot]
  )

  return (
    <>
      {selectedSlot != null && !is3dActive ? (
        <SlotSpotlightViewer
          appType={appType}
          slotId={selectedSlot}
          robotState={robotState}
          invariantContext={invariantContext}
          analysis={analysis}
          liquids={liquids}
          onClose={() => {
            setSelectedSlot(null)
          }}
        />
      ) : null}
      <div className={styles.layout_container}>
        <ResizableContainer
          minWidth={MIN_LEFT_COLUMN_WIDTH_PX}
          maxWidth={MAX_COLUMN_WIDTH_PX}
          edge="right"
          defaultWidth={INITIAL_WIDTH_PX}
          aria-label={t('left_container')}
          className={styles.side_column}
        >
          <CommandSteps
            analysis={analysis}
            currentCommandIndex={filteredSelectedCommandIndex}
            groupedCommands={groupedCommands}
            setSelectedCommand={setSelectedCommand}
            percentComplete={percentComplete}
            handlePause={() => {
              setIsPlaying(false)
            }}
            milliSecondsPerFrame={milliSecondsPerFrame}
            isGlobalPlaying={isPlaying}
          />
        </ResizableContainer>
        <div className={styles.center_column}>
          <div
            className={styles.view_toggle}
            role="group"
            aria-label={t('view_mode')}
          >
            <button
              type="button"
              className={styles.view_toggle_button}
              aria-pressed={viewMode === '2d'}
              onClick={() => {
                setViewMode('2d')
              }}
            >
              {t('view_2d')}
            </button>
            <button
              type="button"
              className={styles.view_toggle_button}
              aria-pressed={is3dActive}
              disabled={!is3dAvailable}
              title={is3dAvailable ? undefined : t('view_3d_flex_only')}
              onClick={() => {
                setViewMode('3d')
                setSelectedSlot(null)
              }}
            >
              {t('view_3d')}
            </button>
          </div>
          {is3dActive ? (
            <div className={styles.view_3d_body}>
              {renderDeck3D != null ? (
                renderDeck3D({
                  commands,
                  currentCommandIndex: selectedCommandIndex,
                  invariantContext,
                  robotType: FLEX_ROBOT_TYPE,
                  liquids,
                  isPlaying,
                  milliSecondsPerFrame,
                  selectedSlot,
                  onSelectSlot: setSelectedSlot,
                  onStepAdvance: advanceToNextStep,
                })
              ) : (
                <Suspense fallback={null}>
                  <Deck3DView
                    commands={commands}
                    currentCommandIndex={selectedCommandIndex}
                    invariantContext={invariantContext}
                    robotType={FLEX_ROBOT_TYPE}
                    liquids={liquids}
                    isPlaying={isPlaying}
                    milliSecondsPerFrame={milliSecondsPerFrame}
                    selectedSlot={selectedSlot}
                    onSelectSlot={setSelectedSlot}
                    onStepAdvance={advanceToNextStep}
                  />
                </Suspense>
              )}
            </div>
          ) : (
            <DeckView
              filteredCommands={filteredCommands}
              commands={analysis.commands}
              liquids={liquids}
              invariantContext={invariantContext}
              robotState={robotState}
              robotType={robotType ?? FLEX_ROBOT_TYPE}
              setSelectedSlot={slot => {
                setSelectedSlot(slot)
              }}
              selectedRunTimeCommand={selectedRunTimeCommand}
            />
          )}
          <div className={styles.controls_container}>
            <PlayBackControls
              isPlaying={isPlaying}
              handlePlayPause={handlePlayPause}
              currentCommandIndex={filteredSelectedCommandIndex}
              numCommandLength={filteredCommands.length}
              commands={filteredCommands}
              setSelectedCommand={setSelectedCommand}
              milliSecondsPerFrame={milliSecondsPerFrame}
              setMilliSecondsPerFrame={setMilliSecondsPerFrame}
              showStepDetails={showStepDetails}
              onClickStepDetails={setShowStepDetails}
            />
          </div>
        </div>
        {showStepDetails ? (
          <ResizableContainer
            minWidth={MIN_RIGHT_COLUMN_WIDTH_PX}
            maxWidth={MAX_COLUMN_WIDTH_PX}
            edge="left"
            defaultWidth={INITIAL_WIDTH_PX}
            aria-label={t('right_container')}
            className={styles.side_column}
          >
            {selectedRunTimeCommand != null ? (
              <StepDetailContainer
                commands={commands}
                robotState={robotState}
                invariantContext={invariantContext}
                currentCommand={selectedRunTimeCommand}
                liquids={liquids}
                robotType={robotType}
              />
            ) : null}
          </ResizableContainer>
        ) : null}
      </div>
    </>
  )
}
