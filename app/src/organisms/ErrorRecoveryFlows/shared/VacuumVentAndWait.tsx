import { useTranslation } from 'react-i18next'

import { TwoColTextAndFailedStepNextStep } from './TwoColTextAndFailedStepNextStep'

import type { ReactNode } from 'react'
import type { RecoveryContentProps } from '../types'

export function VacuumVentAndWait(props: RecoveryContentProps): ReactNode {
  const { t } = useTranslation('error_recovery')
  const { routeUpdateActions, recoveryCommands } = props
  const { proceedNextStep, handleMotionRouting } = routeUpdateActions
  const { ventVacuumModule } = recoveryCommands

  const onContinue = (): Promise<void> => {
    return handleMotionRouting(true).then(() =>
      ventVacuumModule().then(() =>
        handleMotionRouting(false).then(() => {
          proceedNextStep()
        })
      )
    )
  }

  return (
    <TwoColTextAndFailedStepNextStep
      {...props}
      leftColTitle={t('vent_and_wait_title')}
      leftColBodyText={t('vent_and_wait_message')}
      primaryBtnCopy={t('continue')}
      primaryBtnOnClick={onContinue}
    />
  )
}
