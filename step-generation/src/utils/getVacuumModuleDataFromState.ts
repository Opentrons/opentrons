import {
  VACUUM_MODE_PRESSURE,
  VACUUM_MODE_POWER,
  VACUUM_VENT_OPEN,
} from '../constants'

import type { VacuumModuleState } from '../types'

export interface VacuumModuleDataFromState {
  currentPressure: number | null
  targetPressure: number | null
  currentPower: number | null
  targetPower: number | null
  ventStatus: 'opened' | 'closed'
  modeType: typeof VACUUM_MODE_PRESSURE | typeof VACUUM_MODE_POWER
  status: 'idle' | 'holding'
}

export function getVacuumModuleDataFromState(
  moduleState: VacuumModuleState
): VacuumModuleDataFromState {
  const { ventStatus, currentPumpActivity } = moduleState
  const resolvedVentStatus =
    ventStatus === VACUUM_VENT_OPEN ? 'opened' : 'closed'

  if (
    (currentPumpActivity.type === 'timedHold' ||
      currentPumpActivity.type === 'indefiniteHold') &&
    currentPumpActivity.mode === VACUUM_MODE_PRESSURE
  ) {
    return {
      currentPressure: null,
      currentPower: null,
      targetPressure: currentPumpActivity.targetPressure,
      targetPower: null,
      modeType: VACUUM_MODE_PRESSURE,
      ventStatus: resolvedVentStatus,
      status: 'holding',
    }
  }

  if (
    (currentPumpActivity.type === 'timedHold' ||
      currentPumpActivity.type === 'indefiniteHold') &&
    currentPumpActivity.mode === VACUUM_MODE_POWER
  ) {
    return {
      currentPressure: null,
      currentPower: null,
      targetPressure: null,
      targetPower: currentPumpActivity.targetPower,
      modeType: VACUUM_MODE_POWER,
      ventStatus: resolvedVentStatus,
      status: 'holding',
    }
  }

  return {
    currentPressure: null,
    currentPower: null,
    targetPressure: null,
    targetPower: null,
    modeType: VACUUM_MODE_PRESSURE,
    ventStatus: resolvedVentStatus,
    status:
      currentPumpActivity.type === 'profile' ||
      currentPumpActivity.type === 'timedHold' ||
      currentPumpActivity.type === 'indefiniteHold'
        ? 'holding'
        : 'idle',
  }
}
