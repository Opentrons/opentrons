import { useTranslation } from 'react-i18next'

import { DescriptionContent } from '/app/molecules/InterventionModal'

import { RecoverySingleColumnContentWrapper } from './RecoveryContentWrapper'
import { RecoveryFooterButtons } from './RecoveryFooterButtons'

import type { ReactNode } from 'react'
import type { RecoveryContentProps } from '../types'

export function VacuumVentAndWait(props: RecoveryContentProps): ReactNode {
  const { t } = useTranslation('error_recovery')
  const { routeUpdateActions, recoveryCommands } = props
  const { proceedNextStep, goBackPrevStep, handleMotionRouting } =
    routeUpdateActions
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
    <RecoverySingleColumnContentWrapper>
      <DescriptionContent
        headline={t('vent_and_wait_title')}
        message={t('vent_and_wait_message')}
      />
      <RecoveryFooterButtons
        primaryBtnOnClick={onContinue}
        secondaryBtnOnClick={goBackPrevStep}
      />
    </RecoverySingleColumnContentWrapper>
  )
}
