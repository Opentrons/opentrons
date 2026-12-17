import { useEffect, useState } from 'react'

import {
  useCurrentRunStatus,
  useRunControls,
} from '/app/organisms/RunTimeControl'
import { useCurrentRunId } from '/app/resources/runs'

import styles from './holiday.module.css'
import { Snowflakes } from './Snowflakes'

import type { ReactNode } from 'react'
import type { GamePhase } from './RunScreen'

export function Instructions({
  setGamePhase,
}: {
  setGamePhase: (phase: GamePhase) => void
}): ReactNode {
  const [countdown, setCountdown] = useState<string>()
  const runId = useCurrentRunId()
  const { play } = useRunControls(runId)
  const runStatus = useCurrentRunStatus()
  const isPaused = runStatus === 'paused'

  useEffect(() => {
    console.log('runStatus', runStatus)
    if (!isPaused) return
    const interval = setInterval(() => {
      setCountdown((prev: string | undefined) => {
        if (!prev) return 'Ready...'
        if (prev === 'Ready...') {
          return 'Set...'
        }
        if (prev === 'Set...') {
          return 'Go!'
        }
        play()
        setGamePhase('playing')
        return prev
      })
    }, 1000)

    return () => clearInterval(interval)
  }, [isPaused])

  return (
    <div className={styles.background}>
      <div className={styles.textContainer}>
        <div className={styles.instructions_container}>
          <p className={styles.instructions}>
            Use the joystick to move the gripper!
          </p>
          <p className={styles.instructions}>
            Press the button to grab your prize!
          </p>
          <p className={styles.instructions}>You have 30 seconds!</p>
        </div>
        <h2 className={styles.instructions_countdown}>{countdown}</h2>
      </div>
      <Snowflakes />
    </div>
  )
}
