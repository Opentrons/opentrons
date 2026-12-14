import { useTranslation } from 'react-i18next'

import { Chip, COLORS, StyledText } from '@opentrons/components'
import { getVacuumModuleDataFromState } from '@opentrons/step-generation'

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
        : 'N/A'

  return (
    <div className={styles.vacuum_status_container}>
      <div className={styles.vacuum_status_group}>
        <div className={styles.module_details_status}>
          <StyledText desktopStyle="bodyDefaultSemiBold" color={COLORS.grey60}>
            {t('vacuum_pump')}
          </StyledText>
          <Chip
            type={isPumpActive ? 'info' : 'neutral'}
            iconName="connection-status"
            text={isPumpActive ? t('engaged') : t('idle')}
          />
        </div>
        <div className={styles.module_details_status}>
          <StyledText desktopStyle="bodyDefaultRegular" color={COLORS.grey60}>
            {t('target')}
          </StyledText>
          <StyledText desktopStyle="bodyDefaultRegular">
            {targetText}
          </StyledText>
        </div>
        <div className={styles.module_details_status}>
          <StyledText desktopStyle="bodyDefaultRegular" color={COLORS.grey60}>
            {t('current')}
          </StyledText>
          <StyledText desktopStyle="bodyDefaultRegular">{'N/A'}</StyledText>
        </div>
      </div>
      <div className={styles.module_details_status}>
        <StyledText desktopStyle="bodyDefaultSemiBold" color={COLORS.grey60}>
          {t('vent')}
        </StyledText>
        <Chip
          type="neutral"
          hasIcon={false}
          text={ventStatus === 'opened' ? t('open') : t('closed')}
        />
      </div>
    </div>
  )
}
