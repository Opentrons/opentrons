import { RECOVERY_MAP } from '../constants'
import { RetryStepInfo } from '../shared'
import { VacuumVentAndWait } from '../shared/VacuumVentAndWait'
import { SelectRecoveryOption } from './SelectRecoveryOption'

import type { ReactNode } from 'react'
import type { RecoveryContentProps } from '../types'

export function VacuumModuleUnderVacuumRetry(
  props: RecoveryContentProps
): ReactNode {
  const { recoveryMap } = props
  const { step, route } = recoveryMap
  const { VACUUM_MODULE_UNDER_VACUUM_RETRY } = RECOVERY_MAP

  switch (step) {
    case VACUUM_MODULE_UNDER_VACUUM_RETRY.STEPS.VENT_AND_WAIT:
      return <VacuumVentAndWait {...props} />
    case VACUUM_MODULE_UNDER_VACUUM_RETRY.STEPS.RETRY:
      return <RetryStepInfo {...props} />
    default:
      console.warn(
        `VacuumModuleUnderVacuumRetry: ${step} in ${route} not explicitly handled. Rerouting.`
      )
      return <SelectRecoveryOption {...props} />
  }
}
