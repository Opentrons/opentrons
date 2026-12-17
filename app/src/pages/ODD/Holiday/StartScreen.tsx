import { type ReactNode } from 'react'

import { useRunControls } from '/app/organisms/RunTimeControl'
import { useCurrentRunId } from '/app/resources/runs'

import styles from './holiday.module.css'
import { Snowflakes } from './Snowflakes'

export function StartScreen(): ReactNode {
  const runId = useCurrentRunId()
  const { play } = useRunControls(runId)

  return (
    <div className={styles.background} onClick={play}>
      <h1 className={styles.startscreen_title}>Otie's Gripper Madness</h1>
      <p className={styles.startscreen_subtitle}>Tap to start...</p>
      <Snowflakes />
    </div>
  )
}
