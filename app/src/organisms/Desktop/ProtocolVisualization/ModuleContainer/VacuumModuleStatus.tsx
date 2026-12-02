import { useTranslation } from 'react-i18next'

import { Chip, StyledText } from '@opentrons/components'
import { getVacuumModuleDataFromState } from '@opentrons/step-generation'

import { ModuleStatusContainer } from '../ModuleStatusContainer'
import styles from './modulecontainer.module.css'

import type { ReactNode } from 'react'
import type { VacuumModuleState } from '@opentrons/step-generation'

interface VacuumModuleStatusProps {
  moduleState: VacuumModuleState
}

export function VacuumModuleStatus({
  moduleState,
}: VacuumModuleStatusProps): ReactNode {
  const { t } = useTranslation('protocol_visualization')
  const { ventStatus, modeType, status, targetPressure, targetPower } =
    getVacuumModuleDataFromState(moduleState)
  const isPumpActive = status !== 'idle'

  const targetText =
    modeType === 'pressure' && targetPressure != null
      ? t('pressure_value', { pressure: targetPressure })
      : modeType === 'power' && targetPower != null
        ? t('power_value', { power: targetPower })
        : t('n_a')

  return (
    <div className={styles.module_details_status_container}>
      <ModuleStatusContainer title="vacuum_pump">
        <Chip
          type={isPumpActive ? 'info' : 'neutral'}
          iconName="connection-status"
          chipSize="small"
          text={isPumpActive ? t('engaged') : t('idle')}
        />
      </ModuleStatusContainer>
      <ModuleStatusContainer title="current">
        <StyledText desktopStyle="bodyDefaultRegular">{t('n_a')}</StyledText>
      </ModuleStatusContainer>
      <ModuleStatusContainer title="target">
        <StyledText desktopStyle="bodyDefaultRegular">{targetText}</StyledText>
      </ModuleStatusContainer>
      <ModuleStatusContainer title="vent">
        <Chip
          type="neutral"
          iconName="connection-status"
          chipSize="small"
          text={ventStatus === 'opened' ? t('open') : t('closed')}
        />
      </ModuleStatusContainer>
    </div>
  )
}
