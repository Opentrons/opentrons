import { Suspense, lazy, useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useDispatch, useSelector } from 'react-redux'

import {
  FLEX_ROBOT_TYPE,
  THERMOCYCLER_MODULE_TYPE,
} from '@opentrons/shared-data'
import {
  constructInvariantContextFromAnalysis,
  getResultingTimelineFrameFromRunCommands,
} from '@opentrons/step-generation'

import { CommandSteps } from '/app/organisms/Desktop/ProtocolVisualization/CommandSteps'
import { Controls } from '/app/organisms/Desktop/ProtocolVisualization/Controls'
import { DeckView } from '/app/organisms/Desktop/ProtocolVisualization/DeckView'
import {
  ANALYTICS_LAUNCH_PROTOCOL_VISUALIZATION_SPOTLIGHT_WINDOW,
  ANALYTICS_NOTIFICATION_PROTOCOL_VISUALIZATION_VIEWPORT_SIZES,
  useTrackEvent,
} from '/app/redux/analytics'
import {
  getStepDetailViewerClosed,
  stepDetailViewerCloseAction,
  stepDetailViewerOpenAction,
  stepDetailViewerUpdateAction,
} from '/app/redux/shell'
import { useMostRecentCompletedAnalysis } from '/app/resources/runs'
import { getProtocolDisplayName } from '/app/transformations/protocols'

import { StepDetailContainer } from '../StepDetailContainer'
import styles from './visualizercontainer.module.css'

import type { MouseEvent, ReactNode } from 'react'
import type { ProtocolAnalysisOutput } from '@opentrons/shared-data'
import type { GroupedCommands } from '/app/redux/protocol-storage'

// The 3D view pulls in three.js from the protocol-visualization package. Load it only when 3D is opened.
const Deck3DView = lazy(async () => {
  const module = await import('@opentrons/protocol-visualization')
  return { default: module.Deck3DView }
})

type ViewMode = '2d' | '3d'

const INITIAL_MILLISECONDS_PER_FRAME = 1000
const INITIAL_WIDTH_PX = 230
const MIN_CENTER_WIDTH_PX = 148
const MIN_LEFT_COLUMN_WIDTH_PX = 148
const MIN_RIGHT_COLUMN_WIDTH_PX = 172
const MAX_COLUMN_WIDTH_PX = 600
const GUTTER_WIDTH_PX = 16 // left and right gutters

type ResizableColumn = 'left' | 'right'

interface VisualizerContainerProps {
  analysisOutput: ProtocolAnalysisOutput
  runId: string | null
  groupedCommands: GroupedCommands | null
  protocolKey: string
  srcFileNames: string[]
}

export function VisualizerContainer(
  props: VisualizerContainerProps
): ReactNode {
  const dispatch = useDispatch()
  const stepDetailViewerClosed = useSelector(getStepDetailViewerClosed)
  const { runId, analysisOutput, groupedCommands, protocolKey, srcFileNames } =
    props
  const createdDate = new Date(analysisOutput.createdAt)
  const completedProtocolAnalysis = useMostRecentCompletedAnalysis(runId)
  const trackEvent = useTrackEvent()
  const trackEventRef = useRef(trackEvent)
  const analysis = completedProtocolAnalysis ?? analysisOutput
  const { commands, robotType, liquids } = analysis
  const { t } = useTranslation('protocol_visualization')
  const [viewMode, setViewMode] = useState<ViewMode>('2d')
  const is3dAvailable = (robotType ?? FLEX_ROBOT_TYPE) === FLEX_ROBOT_TYPE
  const is3dActive = viewMode === '3d' && is3dAvailable
  const [isPlaying, setIsPlaying] = useState<boolean>(false)
  const [selectedSlot, setSelectedSlot] = useState<string | null>(null)
  const [milliSecondsPerFrame, setMilliSecondsPerFrame] = useState<number>(
    INITIAL_MILLISECONDS_PER_FRAME
  )
  const [isDragging, setIsDragging] = useState<boolean>(false)

  const [selectedCommandId, setSelectedCommand] = useState<string | null>(null)

  // for resizable columns
  const [leftWidth, setLeftWidth] = useState<number>(INITIAL_WIDTH_PX)
  const [rightWidth, setRightWidth] = useState<number>(INITIAL_WIDTH_PX)
  const containerRef = useRef<HTMLDivElement>(null)
  const resizingRef = useRef<ResizableColumn | null>(null)
  const startXRef = useRef<number>(0)
  const startWidthRef = useRef<number>(0)
  const leftWidthRef = useRef<number>(leftWidth)
  const rightWidthRef = useRef<number>(rightWidth)

  useEffect(() => {
    leftWidthRef.current = leftWidth
  }, [leftWidth])

  useEffect(() => {
    rightWidthRef.current = rightWidth
  }, [rightWidth])

  // Note: This useEffect is used to update the trackEventRef.current with the trackEvent prop.
  // This prevents sending duplicate events when the trackEvent prop changes.
  useEffect(() => {
    trackEventRef.current = trackEvent
  }, [trackEvent])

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
    analysisOutput.config,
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

  //  update the data for the spotlight window
  //  whenever the command index changes
  useEffect(
    () => {
      // The 3D view has its own spotlight. The 2D spotlight window is not used there.
      if (selectedCommandId == null || is3dActive) return

      const nextIndex = commands.findIndex(c => c.id === selectedCommandId)
      if (nextIndex < 0) return

      const nextSpotlight = {
        protocolKey,
        slot: selectedSlot,
        command: commands[nextIndex],
        robotState,
        invariantContext,
        analysis,
        liquids,
      }

      if (nextSpotlight.slot != null && nextSpotlight.command != null) {
        dispatch(stepDetailViewerUpdateAction(nextSpotlight))
      }
    },
    // FIXME(2026-03-03): Supply all missing dependencies, if it's safe. If it's unsafe, explain why.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [
      selectedCommandId,
      selectedSlot,
      protocolKey,
      robotState,
      invariantContext,
      analysis,
      liquids,
      commands,
    ]
  )

  const isThermocyclerAttached = Object.keys(robotState.modules).some(
    id => invariantContext.moduleEntities[id].type === THERMOCYCLER_MODULE_TYPE
  )

  const protocolDisplayName = getProtocolDisplayName(
    protocolKey,
    srcFileNames,
    analysisOutput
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

  const handleMouseDown = (
    e: MouseEvent<HTMLDivElement>,
    column: ResizableColumn
  ): void => {
    e.preventDefault()
    setIsDragging(true)
    resizingRef.current = column
    startXRef.current = e.clientX
    startWidthRef.current = column === 'left' ? leftWidth : rightWidth

    window.addEventListener('mousemove', handleMouseMove)
    window.addEventListener('mouseup', handleMouseUp)
  }

  const handleMouseMove = useCallback((e: globalThis.MouseEvent) => {
    if (resizingRef.current === null) return

    const containerWidth = containerRef.current?.clientWidth ?? 0
    if (containerWidth === 0) return

    const deltaX = e.clientX - startXRef.current

    if (resizingRef.current === 'left') {
      const newWidth = startWidthRef.current + deltaX
      // calculate the remaining width of the center column
      const centerWidth =
        containerWidth - newWidth - rightWidthRef.current - 2 * GUTTER_WIDTH_PX

      if (
        newWidth >= MIN_LEFT_COLUMN_WIDTH_PX &&
        newWidth <= MAX_COLUMN_WIDTH_PX &&
        centerWidth >= MIN_CENTER_WIDTH_PX
      ) {
        setLeftWidth(newWidth)
      }
    } else if (resizingRef.current === 'right') {
      const newWidth = startWidthRef.current - deltaX
      const centerWidth =
        containerWidth - leftWidthRef.current - newWidth - 2 * GUTTER_WIDTH_PX

      if (
        newWidth >= MIN_RIGHT_COLUMN_WIDTH_PX &&
        newWidth <= MAX_COLUMN_WIDTH_PX &&
        centerWidth >= MIN_CENTER_WIDTH_PX
      ) {
        setRightWidth(newWidth)
      }
    }
  }, [])

  const handleMouseUp = useCallback((): void => {
    setIsDragging(false)
    resizingRef.current = null
    window.removeEventListener('mousemove', handleMouseMove)
    window.removeEventListener('mouseup', handleMouseUp)
  }, [handleMouseMove])

  const handleMouseMoveRef = useRef(handleMouseMove)
  const handleMouseUpRef = useRef(handleMouseUp)

  useEffect(() => {
    handleMouseMoveRef.current = handleMouseMove
    handleMouseUpRef.current = handleMouseUp
  }, [handleMouseMove, handleMouseUp])

  useEffect(() => {
    return () => {
      window.removeEventListener('mousemove', handleMouseMoveRef.current)
      window.removeEventListener('mouseup', handleMouseUpRef.current)
    }
  }, [])

  useEffect(() => {
    return () => {
      dispatch(stepDetailViewerCloseAction({ protocolKey }))
    }
  }, [dispatch, protocolKey])

  useEffect(() => {
    if (
      stepDetailViewerClosed != null &&
      stepDetailViewerClosed.protocolKey === protocolKey
    ) {
      setSelectedSlot(null)
    }
  }, [protocolKey, stepDetailViewerClosed])

  useEffect(() => {
    return () => {
      trackEventRef.current({
        name: ANALYTICS_NOTIFICATION_PROTOCOL_VISUALIZATION_VIEWPORT_SIZES,
        properties: {
          'Window Width': window.innerWidth,
          'Window Height': window.innerHeight,
          'Left Column Width': leftWidthRef.current,
          'Right Column Width': rightWidthRef.current,
        },
      })
    }
  }, [])

  return (
    <div ref={containerRef} className={styles.layout_container}>
      {/* Left Column is resizable */}
      <div className={styles.left_column} style={{ width: `${leftWidth}px` }}>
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
      </div>
      {/* Gutter between left & center */}
      <div
        className={`${styles.gutter} ${isDragging ? styles.grabbing : ''}`}
        onMouseDown={(e: MouseEvent<HTMLDivElement>) => {
          handleMouseDown(e, 'left')
        }}
      />
      <div className={styles.center_column}>
        <Controls
          protocolName={protocolDisplayName}
          numErrors={analysis.errors.length}
          numCommandLength={filteredCommands.length}
          currentCommandIndex={filteredSelectedCommandIndex}
          setSelectedCommand={setSelectedCommand}
          handlePlayPause={handlePlayPause}
          isPlaying={isPlaying}
          commands={filteredCommands}
          groupedCommands={groupedCommands}
          milliSecondsPerFrame={milliSecondsPerFrame}
          setMilliSecondsPerFrame={setMilliSecondsPerFrame}
          useSpeedMultiplier={is3dActive}
        />
        <div
          className={styles.view_toggle}
          role="group"
          aria-label={t('view_mode')}
        >
          <button
            type="button"
            className={styles.view_toggle_button}
            aria-pressed={!is3dActive}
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
          </div>
        ) : (
          <DeckView
            filteredCommands={filteredCommands}
            commands={analysis.commands}
            liquids={liquids}
            invariantContext={invariantContext}
            robotState={robotState}
            robotType={robotType ?? FLEX_ROBOT_TYPE}
            selectedSlot={selectedSlot}
            setSelectedSlot={slot => {
              setSelectedSlot(slot)
              if (selectedRunTimeCommand != null && typeof slot === 'string') {
                trackEvent({
                  name: ANALYTICS_LAUNCH_PROTOCOL_VISUALIZATION_SPOTLIGHT_WINDOW,
                  properties: {},
                })
                dispatch(
                  stepDetailViewerOpenAction({
                    protocolKey,
                    slot,
                    command: selectedRunTimeCommand,
                    robotState,
                    invariantContext,
                    analysis,
                    liquids,
                  })
                )
              }
            }}
            selectedRunTimeCommand={selectedRunTimeCommand}
          />
        )}
      </div>
      {/* Gutter between center & right */}
      <div
        className={`${styles.gutter} ${isDragging ? styles.grabbing : ''}`}
        onMouseDown={(e: MouseEvent<HTMLDivElement>) => {
          handleMouseDown(e, 'right')
        }}
      />
      {/* Right Column is resizable */}
      <div className={styles.right_column} style={{ width: `${rightWidth}px` }}>
        {selectedRunTimeCommand != null ? (
          <StepDetailContainer
            protocolKey={protocolKey}
            commands={commands}
            robotState={robotState}
            invariantContext={invariantContext}
            currentCommand={selectedRunTimeCommand}
            liquids={liquids}
            robotType={robotType ?? undefined}
          />
        ) : null}
      </div>
    </div>
  )
}
