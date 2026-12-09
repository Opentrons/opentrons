import { describe, expect, it } from 'vitest'

import { VACUUM_MODULE_TYPE } from '@opentrons/shared-data'

import {
  VACUUM_MODE_POWER,
  VACUUM_MODE_PRESSURE,
  VACUUM_VENT_CLOSED,
  VACUUM_VENT_OPEN,
} from '../../constants'
import { getVacuumModuleDataFromState } from '../getVacuumModuleDataFromState'

import type { VacuumModuleState } from '../../types'

const baseState = (): VacuumModuleState => ({
  type: VACUUM_MODULE_TYPE,
  ventStatus: VACUUM_VENT_CLOSED,
  numPumpActivitiesStarted: 0,
  currentPumpActivity: { type: 'pumpDeactivated' },
})

describe('getVacuumModuleDataFromState', () => {
  it('maps deactivated pump to idle with null targets', () => {
    expect(getVacuumModuleDataFromState(baseState())).toEqual({
      currentPressure: null,
      currentPower: null,
      targetPressure: null,
      targetPower: null,
      modeType: VACUUM_MODE_PRESSURE,
      ventStatus: 'closed',
      status: 'idle',
    })
  })

  it('maps pressure hold to holding with target pressure', () => {
    const state = baseState()
    state.currentPumpActivity = {
      type: 'indefiniteHold',
      mode: VACUUM_MODE_PRESSURE,
      targetPressure: -500,
    }
    state.ventStatus = VACUUM_VENT_OPEN

    expect(getVacuumModuleDataFromState(state)).toEqual({
      currentPressure: null,
      currentPower: null,
      targetPressure: -500,
      targetPower: null,
      modeType: VACUUM_MODE_PRESSURE,
      ventStatus: 'opened',
      status: 'holding',
    })
  })

  it('maps power hold to holding with target power', () => {
    const state = baseState()
    state.currentPumpActivity = {
      type: 'timedHold',
      mode: VACUUM_MODE_POWER,
      targetPower: 75,
      durationSeconds: 10,
      taskId: 'task-1',
      ventAfter: false,
    }

    expect(getVacuumModuleDataFromState(state)).toEqual({
      currentPressure: null,
      currentPower: null,
      targetPressure: null,
      targetPower: 75,
      modeType: VACUUM_MODE_POWER,
      ventStatus: 'closed',
      status: 'holding',
    })
  })

  it('maps profile activity to holding without targets', () => {
    const state = baseState()
    state.currentPumpActivity = {
      type: 'profile',
      profileElements: [],
      taskId: 'task-2',
      ventAfter: true,
    }

    expect(getVacuumModuleDataFromState(state)).toMatchObject({
      status: 'holding',
      targetPressure: null,
      targetPower: null,
    })
  })
})
