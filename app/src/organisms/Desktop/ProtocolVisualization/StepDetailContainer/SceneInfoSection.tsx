import { useMemo } from 'react'

import {
  SceneInfoReadout,
  computeStepSceneInfo,
} from '@opentrons/protocol-visualization'

import type { ReactNode } from 'react'
import type { Liquid, RunTimeCommand } from '@opentrons/shared-data'
import type { InvariantContext } from '@opentrons/step-generation'

interface SceneInfoSectionProps {
  commands: RunTimeCommand[]
  currentCommand: RunTimeCommand
  invariantContext: InvariantContext
  liquids: Liquid[]
}

/** Scene numbers for the selected step. Loaded with the detail card when a Flex protocol is open. */
export function SceneInfoSection({
  commands,
  currentCommand,
  invariantContext,
  liquids,
}: SceneInfoSectionProps): ReactNode {
  const info = useMemo(() => {
    const index = commands.findIndex(
      command => command.id === currentCommand.id
    )
    if (index < 0) return null
    return computeStepSceneInfo({ commands, index, invariantContext, liquids })
  }, [commands, currentCommand, invariantContext, liquids])

  return info != null ? <SceneInfoReadout info={info} /> : null
}
