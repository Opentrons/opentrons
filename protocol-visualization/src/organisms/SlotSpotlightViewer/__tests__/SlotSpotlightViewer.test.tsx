import { screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  VACUUM_MODULE_DOCK_A4_ADDRESSABLE_AREA,
  VACUUM_MODULE_TYPE,
} from '@opentrons/shared-data'

import { SlotSpotlightViewer } from '..'
import { renderWithProviders } from '../../../__testing-utils__'
import { i18n } from '../../../i18n'

import type { ComponentProps } from 'react'
import type { ProtocolAnalysisOutput } from '@opentrons/shared-data'
import type { InvariantContext, RobotState } from '@opentrons/step-generation'

vi.mock('../../SlotDetails', () => ({
  SlotDetails: () => <div>mock SlotDetails</div>,
}))

const render = (props: ComponentProps<typeof SlotSpotlightViewer>) => {
  return renderWithProviders(<SlotSpotlightViewer {...props} />, {
    i18nInstance: i18n,
  })
}

const mockRobotState = { modules: {} } as unknown as RobotState
const mockInvariantContext = {
  moduleEntities: {},
} as unknown as InvariantContext
const mockAnalysis = {} as ProtocolAnalysisOutput

describe('SlotSpotlightViewer', () => {
  let props: ComponentProps<typeof SlotSpotlightViewer>

  beforeEach(() => {
    props = {
      appType: 'web',
      slotId: 'A1',
      robotState: mockRobotState,
      invariantContext: mockInvariantContext,
      analysis: mockAnalysis,
      liquids: [],
      onClose: vi.fn(),
    }
  })

  it('should render the slot label and Slot Spotlight title in the modal header', () => {
    render(props)
    expect(screen.getByTestId('RobotInfoLabel_A1')).toBeInTheDocument()
    expect(screen.getByText('Slot Spotlight')).toBeInTheDocument()
    expect(screen.getByRole('dialog')).toHaveAttribute(
      'aria-labelledby',
      'slot-spotlight-header'
    )
    expect(screen.getByText('mock SlotDetails')).toBeInTheDocument()
  })

  it('should map hopper fake locations to the real slot id on the slot label', () => {
    props.slotId = 'hopperA4'
    render(props)
    expect(screen.getByTestId('RobotInfoLabel_A4')).toBeInTheDocument()
    expect(
      screen.queryByTestId('RobotInfoLabel_hopperA4')
    ).not.toBeInTheDocument()
  })

  it('should map the vacuum dock addressable area to A4 on the slot label', () => {
    props.slotId = VACUUM_MODULE_DOCK_A4_ADDRESSABLE_AREA
    render(props)
    expect(screen.getByTestId('RobotInfoLabel_A4')).toBeInTheDocument()
    expect(
      screen.queryByTestId(
        `RobotInfoLabel_${VACUUM_MODULE_DOCK_A4_ADDRESSABLE_AREA}`
      )
    ).not.toBeInTheDocument()
  })

  it('should show the vacuum module icon next to the vacuum dock A4 label', () => {
    props.slotId = VACUUM_MODULE_DOCK_A4_ADDRESSABLE_AREA
    props.robotState = {
      modules: {
        vacuumId: { slot: 'A3', moduleState: {} },
      },
    } as unknown as RobotState
    props.invariantContext = {
      moduleEntities: {
        vacuumId: { type: VACUUM_MODULE_TYPE, model: 'vacuumModuleV1' },
      },
    } as unknown as InvariantContext
    render(props)
    expect(screen.getByTestId('RobotInfoLabel_A4')).toBeInTheDocument()
    expect(screen.getByTestId('RobotInfoLabel_ot-vacuum')).toBeInTheDocument()
  })

  it('should return null for the desktop app', () => {
    props.appType = 'desktop'
    render(props)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.queryByText('Slot Spotlight')).not.toBeInTheDocument()
  })
})
