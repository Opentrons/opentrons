import { screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import {
  fixture96Plate,
  VACUUM_MODULE_DOCK_A4_ADDRESSABLE_AREA,
  VACUUM_MODULE_TYPE,
} from '@opentrons/shared-data'

import { renderWithProviders } from '/app/__testing-utils__'
import { i18n } from '/app/i18n'

import { SlotDetails } from '..'

import type { ComponentProps } from 'react'
import type { InvariantContext, RobotState } from '@opentrons/step-generation'

const VACUUM_ID = 'vacuumId'
const LABWARE_ID = 'plateId'

const createRobotState = (labwareStack: string[] | null): RobotState =>
  ({
    labware:
      labwareStack == null ? {} : { [LABWARE_ID]: { stack: labwareStack } },
    pipettes: {},
    modules: {
      [VACUUM_ID]: {
        slot: 'A3',
        moduleState: { type: VACUUM_MODULE_TYPE, ventStatus: 'open' },
      },
    },
    liquidState: { pipettes: {}, labware: {}, trashBins: {}, wasteChute: {} },
    tipState: { pipettes: {}, tipracks: {} },
  }) as unknown as RobotState

const invariantContext = {
  labwareEntities: {
    [LABWARE_ID]: {
      id: LABWARE_ID,
      labwareDefURI: 'opentrons/fixture_96_plate/1',
      def: fixture96Plate,
      pythonName: 'plate',
    },
  },
  trashBinEntities: {},
  wasteChuteEntities: {},
  moduleEntities: {
    [VACUUM_ID]: {
      id: VACUUM_ID,
      type: VACUUM_MODULE_TYPE,
      model: 'vacuumModuleV1',
    },
  },
  pipetteEntities: {},
} as unknown as InvariantContext

const render = (
  props: Partial<ComponentProps<typeof SlotDetails>> = {}
): void => {
  renderWithProviders(
    <SlotDetails
      slotId={VACUUM_MODULE_DOCK_A4_ADDRESSABLE_AREA}
      robotState={createRobotState(null)}
      invariantContext={invariantContext}
      analysis={{ robotType: 'OT-3 Standard', commands: [] } as any}
      liquids={[]}
      {...props}
    />,
    { i18nInstance: i18n }
  )
}

describe('SlotDetails vacuum dock', () => {
  it('shows the vacuum module icon for an empty dock', () => {
    render()
    expect(screen.getByTestId('RobotInfoLabel_ot-vacuum')).toBeInTheDocument()
  })

  it('shows the vacuum module icon when labware is on the dock', () => {
    render({
      robotState: createRobotState([
        LABWARE_ID,
        'vacuumDock',
        VACUUM_ID,
        VACUUM_MODULE_DOCK_A4_ADDRESSABLE_AREA,
      ]),
    })
    expect(screen.getByTestId('RobotInfoLabel_ot-vacuum')).toBeInTheDocument()
  })
})
