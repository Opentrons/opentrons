import { screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { renderWithProviders } from '/app/__testing-utils__'
import { i18n } from '/app/i18n'
import { clickButtonLabeled } from '/app/organisms/ErrorRecoveryFlows/__tests__/util'

import { VacuumVentAndWait } from '../VacuumVentAndWait'

import type { Mock } from 'vitest'
import type { ComponentProps } from 'react'

describe('VacuumVentAndWait', () => {
  let props: ComponentProps<typeof VacuumVentAndWait>
  let mockHandleMotionRouting: Mock
  let mockVentVacuumModule: Mock
  let mockProceedNextStep: Mock

  beforeEach(() => {
    mockHandleMotionRouting = vi.fn(() => Promise.resolve())
    mockVentVacuumModule = vi.fn(() => Promise.resolve())
    mockProceedNextStep = vi.fn()

    props = {
      routeUpdateActions: {
        handleMotionRouting: mockHandleMotionRouting,
        proceedNextStep: mockProceedNextStep,
        goBackPrevStep: vi.fn(),
      } as any,
      recoveryCommands: {
        ventVacuumModule: mockVentVacuumModule,
      } as any,
      stepCounts: { hasRunDiverged: false },
    } as any
  })

  const render = (props: ComponentProps<typeof VacuumVentAndWait>) => {
    return renderWithProviders(<VacuumVentAndWait {...props} />, {
      i18nInstance: i18n,
    })[0]
  }

  it('renders the vent step copy and the failed step column', () => {
    render(props)

    screen.getByText('Module still under vacuum')
    screen.getByText(
      'The robot will open the vent on the vacuum module and wait for the pressure to equalize. It will then retry the move.'
    )
    screen.getByText('Failed step')
  })

  it('vents the module before moving to the retry step', async () => {
    render(props)

    clickButtonLabeled('Continue')

    await waitFor(() => {
      expect(mockHandleMotionRouting).toHaveBeenNthCalledWith(1, true)
    })
    await waitFor(() => {
      expect(mockVentVacuumModule).toHaveBeenCalled()
    })
    await waitFor(() => {
      expect(mockHandleMotionRouting).toHaveBeenNthCalledWith(2, false)
    })
    await waitFor(() => {
      expect(mockProceedNextStep).toHaveBeenCalled()
    })
  })
})
