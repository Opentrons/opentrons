import { useEffect, useState } from 'react'

import { useCurrentRunId, useNotifyAllCommandsQuery } from '/app/resources/runs'

import { GrabbingPrize } from './GrabbingPrize'
import styles from './holiday.module.css'
import { Instructions } from './Instructions'
import { Snowflakes } from './Snowflakes'
import { RadialTimer } from './Timer'

import type { Dispatch, ReactNode, SetStateAction } from 'react'

const GAME_TIME_MS = 30000

function TimerScreen({
  setGamePhase,
}: {
  setGamePhase: Dispatch<SetStateAction<GamePhase>>
}): ReactNode {
  const [start] = useState(Date.now())

  useEffect(() => {
    const t = setTimeout(() => {
      setGamePhase(prev => (prev === 'playing' ? 'grabbing' : prev))
    }, GAME_TIME_MS + 1000)
    return () => clearTimeout(t)
  })

  return (
    <div className={styles.background}>
      <div className={styles.timer_container}>
        <RadialTimer from={start} until={start + 30000} />
      </div>
      <Snowflakes />
    </div>
  )
}

export type GamePhase = 'loading' | 'instructions' | 'playing' | 'grabbing'

export function RunScreen(): ReactNode {
  const runId = useCurrentRunId()

  const [gamePhase, setGamePhase] = useState<GamePhase>('loading')

  const { data: commands } = useNotifyAllCommandsQuery(
    runId,
    {
      pageLength: 5,
    },
    {
      refetchInterval: 2000,
    }
  )

  useEffect(() => {
    if (!commands?.data) {
      console.log('no commands')
      return
    }
    if (
      gamePhase === 'playing' &&
      commands.data.some(
        command =>
          command.commandType === 'comment' &&
          command.params.message === 'grabbing'
      )
    ) {
      console.log('grabbing')
      setGamePhase('grabbing')
    }
  }, [commands, gamePhase])

  switch (gamePhase) {
    case 'loading':
    case 'instructions':
      return <Instructions setGamePhase={setGamePhase} />
    case 'playing':
      return <TimerScreen setGamePhase={setGamePhase} />
    case 'grabbing':
      return <GrabbingPrize />
  }
}
