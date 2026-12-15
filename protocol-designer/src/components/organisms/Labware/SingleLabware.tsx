import { LabwareRender, RobotWorkSpace } from '@opentrons/components'
import { getLabwareViewBox } from '@opentrons/shared-data'

import type { ComponentProps, ReactNode } from 'react'

type Props = ComponentProps<typeof LabwareRender>

/** Avoid boilerplate for viewbox-based-on-labware-dimensions */
export function SingleLabware(props: Props): ReactNode {
  const viewBox = getLabwareViewBox(props.definition)
  return (
    <RobotWorkSpace
      viewBox={`${viewBox.minX} ${viewBox.minY} ${viewBox.xDimension} ${viewBox.yDimension}`}
    >
      {() => <LabwareRender {...props} />}
    </RobotWorkSpace>
  )
}
