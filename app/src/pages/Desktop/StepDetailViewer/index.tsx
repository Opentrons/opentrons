import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useParams } from 'react-router-dom'

import { SlotDetails } from '/app/organisms/Desktop/ProtocolVisualization/SlotDetails'
import { remote } from '/app/redux/shell/remote'

import { SkeletonForSlotDetail } from './SkeletonForSlotDetail'
import styles from './stepdetailviewer.module.css'

import type { ReactNode } from 'react'
import type {
  Liquid,
  ProtocolAnalysisOutput,
  RunTimeCommand,
} from '@opentrons/shared-data'
import type { InvariantContext, RobotState } from '@opentrons/step-generation'

interface StepDetailData {
  analysis: ProtocolAnalysisOutput
  robotState: RobotState
  invariantContext: InvariantContext
  command: RunTimeCommand
  slot: string
  liquids: Liquid[]
}
interface StepDetailViewerParams {
  protocolKey: string
}

export function StepDetailViewer(): ReactNode {
  const { protocolKey } = useParams<
    keyof StepDetailViewerParams
  >() as StepDetailViewerParams

  const [data, setData] = useState<StepDetailData | null>(null)
  const [loading, setLoading] = useState(true)
  const [isReadyToShow, setIsReadyToShow] = useState(false)
  const contentRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    let isMounted = true

    const fetchData = async (): Promise<void> => {
      try {
        const result: StepDetailData =
          await global.APP_SHELL_REMOTE.ipcRenderer.invoke(
            'get-step-detail-data',
            protocolKey
          )
        if (isMounted) {
          setData(result)
          setLoading(false)
        }
      } catch (error) {
        console.error(error)
        if (isMounted) {
          setLoading(false)
        }
      }
    }

    // initial fetch
    void fetchData()

    // listen for updates
    const listener = (_event: unknown, updatedKey: string): void => {
      if (updatedKey === protocolKey) {
        void fetchData()
      }
    }

    global.APP_SHELL_REMOTE.ipcRenderer.on('step-detail-data-updated', listener)

    return () => {
      isMounted = false
      global.APP_SHELL_REMOTE.ipcRenderer.removeListener(
        'step-detail-data-updated',
        listener
      )
    }
  }, [protocolKey])

  useLayoutEffect(() => {
    const contentEl = contentRef.current
    const cancelled = { current: false }

    if (data != null && contentEl != null) {
      void remote.secondaryWindow
        .fitToContent(contentEl.scrollHeight)
        .then(() => {
          if (!cancelled.current) {
            setIsReadyToShow(true)
          }
        })
    }

    return () => {
      cancelled.current = true
    }
  }, [data])

  if (loading || data === null) {
    return loading ? <SkeletonForSlotDetail /> : <div>no data found</div>
  }

  const { slot, robotState, invariantContext, analysis, liquids } = data

  return (
    <>
      {!isReadyToShow ? <SkeletonForSlotDetail /> : null}
      <div
        ref={contentRef}
        className={isReadyToShow ? undefined : styles.hidden_while_sizing}
      >
        <SlotDetails
          slotId={slot}
          robotState={robotState}
          invariantContext={invariantContext}
          analysis={analysis}
          liquids={liquids}
        />
      </div>
    </>
  )
}
