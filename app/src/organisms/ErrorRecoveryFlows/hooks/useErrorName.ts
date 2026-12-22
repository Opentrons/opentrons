import { useTranslation } from 'react-i18next'

import { ERROR_KINDS } from '../constants'

import type { ErrorKind } from '../types'

// Returns the user-facing name of the errorKind.
export function useErrorName(errorKind: ErrorKind): string {
  const { t } = useTranslation('error_recovery')

  switch (errorKind) {
    case ERROR_KINDS.NO_LIQUID_DETECTED:
      return t('no_liquid_detected')
    case ERROR_KINDS.OVERPRESSURE_PREPARE_TO_ASPIRATE:
      return t('pipette_overpressure')
    case ERROR_KINDS.OVERPRESSURE_WHILE_ASPIRATING:
      return t('pipette_overpressure')
    case ERROR_KINDS.OVERPRESSURE_WHILE_DISPENSING:
      return t('pipette_overpressure')
    case ERROR_KINDS.TIP_NOT_DETECTED:
      return t('tip_not_detected')
    case ERROR_KINDS.TIP_DROP_FAILED:
      return t('tip_drop_failed')
    case ERROR_KINDS.GRIPPER_ERROR:
      return t('gripper_error')
    case ERROR_KINDS.STALL_OR_COLLISION:
      return t('stall_or_collision_error')
    case ERROR_KINDS.STACKER_STALLED:
      return t('stacker_stall_or_collision_error')
    case ERROR_KINDS.STACKER_HOPPER_EMPTY:
      return t('stacker_empty')
    case ERROR_KINDS.STACKER_SHUTTLE_MISSING:
      return t('shuttle_missing')
    case ERROR_KINDS.STACKER_SHUTTLE_EMPTY:
      return t('labware_not_retrieved')
    case ERROR_KINDS.STACKER_SHUTTLE_OCCUPIED:
      return t('stacker_shuttle_full')
    case ERROR_KINDS.STACKER_HOPPER_OR_SHUTTLE_EMPTY:
      return t('stacker_error')
    case ERROR_KINDS.STACKER_SHUTTLE_STORE_EMPTY:
      return t('stacker_shuttle_store_empty')
    case ERROR_KINDS.VACUUM_CARBOY_FULL:
      return t('waste_carboy_full')
    case ERROR_KINDS.VACUUM_PRESSURE_NOT_REACHED:
      return t('vacuum_failure')
    case ERROR_KINDS.VACUUM_MODULE_UNDER_VACUUM:
      return t('vacuum_module_under_vacuum')
    default:
      return t('error')
  }
}
