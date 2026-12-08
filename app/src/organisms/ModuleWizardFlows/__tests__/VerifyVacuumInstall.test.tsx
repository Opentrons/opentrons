import { fireEvent, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { mockVacuumModule } from '@opentrons/api-client'
import { VACUUM_MODULE_V1_FIXTURE } from '@opentrons/shared-data'

import { renderWithProviders } from '/app/__testing-utils__'
import { i18n } from '/app/i18n'
import { mockAttachedPipetteInformation } from '/app/resources/instruments/__fixtures__'

import { VerifyVacuumInstall } from '../VerifyVacuumInstall'

import type { Mock } from 'vitest'
import type { ComponentProps } from 'react'
import type { CutoutConfig, DeckConfiguration } from '@opentrons/shared-data'

const render = (props: ComponentProps<typeof VerifyVacuumInstall>) => {
  return renderWithProviders(<VerifyVacuumInstall {...props} />, {
    i18nInstance: i18n,
  })[0]
}

const mockDeckConfig: DeckConfiguration = [
  {
    cutoutId: 'cutoutA3',
    cutoutFixtureId: VACUUM_MODULE_V1_FIXTURE,
    opentronsModuleSerialNumber: 'vac123',
  } as CutoutConfig,
]

const mockVacuumModuleWithLivePressure = {
  ...mockVacuumModule,
  data: {
    ...mockVacuumModule.data,
    currentPressure: -120,
    targetPressure: -500,
  },
}

const vacuumModuleAtPressure = (
  currentPressure: number
): typeof mockVacuumModuleWithLivePressure => ({
  ...mockVacuumModule,
  data: {
    ...mockVacuumModule.data,
    currentPressure,
    targetPressure: -500,
  },
})

describe('VerifyVacuumInstall', () => {
  let props: ComponentProps<typeof VerifyVacuumInstall>
  let chainRunCommands: Mock

  beforeEach(() => {
    chainRunCommands = vi
      .fn()
      .mockResolvedValue([{ data: { status: 'succeeded' } }])
    props = {
      proceed: vi.fn(),
      goBack: vi.fn(),
      restartSetup: vi.fn(),
      chainRunCommands: chainRunCommands as ComponentProps<
        typeof VerifyVacuumInstall
      >['chainRunCommands'],
      isRobotMoving: false,
      isModuleUpdating: false,
      setIsModuleUpdating: vi.fn(),
      attachedModule: mockVacuumModule,
      attachedModules: [mockVacuumModuleWithLivePressure],
      attachedPipette: mockAttachedPipetteInformation,
      errorMessage: null,
      setErrorMessage: vi.fn(),
      isDoorOpenError: false,
      setIsDoorOpenError: vi.fn(),
      dismissDoorOpenError: vi.fn(),
      sendIdentifyModule: vi.fn(),
      isOnDevice: false,
      deckConfig: mockDeckConfig,
      maintenanceRunId: 'maintenance-run-id',
      setExitCleanupCommands: vi.fn(),
    }
  })

  afterEach(() => {
    vi.clearAllMocks()
  })

  it('registers vacuum cleanup commands while mounted', () => {
    const { unmount } = render(props)

    expect(props.setExitCleanupCommands).toHaveBeenCalledWith(
      expect.arrayContaining([
        expect.objectContaining({
          commandType: 'vacuumModule/stopVacuum',
        }),
        expect.objectContaining({
          commandType: 'vacuumModule/openVent',
        }),
      ])
    )

    unmount()

    expect(props.setExitCleanupCommands).toHaveBeenCalledWith([])
  })

  it('renders tube connection instructions first', () => {
    render(props)

    screen.getByText('Check all tube connections are secure')
    screen.getByText(
      'All tubes must be securely connected to maintain an airtight seal.'
    )
    screen.getByText('Push each tube in until it clicks into place.')
  })

  it('shows collar instructions after continuing from tube connections', () => {
    render(props)

    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))

    screen.getByText('Prepare to test vacuum pressure')
    screen.getByText(
      'Place the vacuum collar onto the base, then add a solid, non-filter plate on top. Ensure the collar and plate are fully seated before continuing.'
    )
    screen.getByText(
      'Once the placements are confirmed, the system will check whether it can reach the target vacuum pressure.'
    )
  })

  it('goes back to the previous wizard step from tube connections', () => {
    render(props)

    fireEvent.click(screen.getByRole('button', { name: 'back' }))

    expect(props.goBack).toHaveBeenCalled()
  })

  it('goes back to tube connections from the collar screen', () => {
    render(props)

    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
    fireEvent.click(screen.getByRole('button', { name: 'back' }))

    screen.getByText('Check all tube connections are secure')
  })

  it('runs the vacuum pressure command and shows success until continue', async () => {
    let resolveVerify: (value: unknown) => void = () => {}
    chainRunCommands.mockImplementationOnce(
      () =>
        new Promise(resolve => {
          resolveVerify = resolve
        })
    )
    props.attachedModules = [vacuumModuleAtPressure(-60)]
    const { rerender } = render(props)

    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))

    screen.getByText('Stand back, reaching target vacuum pressure')
    props.attachedModules = [vacuumModuleAtPressure(-510)]
    rerender(<VerifyVacuumInstall {...props} />)
    props.attachedModules = [vacuumModuleAtPressure(-20)]
    rerender(<VerifyVacuumInstall {...props} />)
    resolveVerify([{ data: { status: 'succeeded' } }])

    await waitFor(() => {
      expect(chainRunCommands).toHaveBeenCalledWith(
        expect.arrayContaining([
          expect.objectContaining({
            commandType: 'vacuumModule/startSetVacuumPressure',
          }),
          expect.objectContaining({
            commandType: 'waitForTasks',
          }),
        ]),
        false
      )
    })
    await waitFor(() => {
      expect(chainRunCommands).toHaveBeenCalledWith(
        expect.arrayContaining([
          expect.objectContaining({
            commandType: 'vacuumModule/stopVacuum',
          }),
        ]),
        true
      )
    })
    await screen.findByText('Target vacuum pressure reached')
    expect(screen.queryByText('successfully set up')).not.toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: 'Finish' })
    ).not.toBeInTheDocument()
    expect(props.proceed).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
    expect(props.proceed).toHaveBeenCalled()
  })

  it('does not pass when commands succeed without reaching target pressure', async () => {
    props.attachedModules = [vacuumModuleAtPressure(-60.4)]

    render(props)

    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))

    await screen.findByText('Target vacuum pressure unmet: -60.4 / -500 mbar')
    expect(
      screen.queryByText('Target vacuum pressure reached')
    ).not.toBeInTheDocument()
    expect(props.proceed).not.toHaveBeenCalled()
  })

  it('does not pass a retry that succeeds without a new pull', async () => {
    chainRunCommands.mockRejectedValueOnce(new Error('pressure not reached'))
    chainRunCommands.mockResolvedValueOnce([])
    props.attachedModules = [vacuumModuleAtPressure(-60.4)]

    render(props)

    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))

    await screen.findByText('Target vacuum pressure unmet: -60.4 / -500 mbar')
    fireEvent.click(screen.getByRole('button', { name: /try again/i }))
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))

    await screen.findByText('Target vacuum pressure unmet: -60.4 / -500 mbar')
    expect(
      screen.queryByText('Target vacuum pressure reached')
    ).not.toBeInTheDocument()
    expect(props.proceed).not.toHaveBeenCalled()
  })

  it('shows retry and continue anyway after a failed verification', async () => {
    chainRunCommands.mockRejectedValueOnce(new Error('pressure not reached'))
    chainRunCommands.mockResolvedValueOnce([])

    render(props)

    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))

    await screen.findByText('Target vacuum pressure unmet: -120 / -500 mbar')
    screen.getByText(
      'Ensure tube connections are secure and the collar and non-filter plate are fully seated. Try again or continue setup.'
    )
    screen.getByRole('button', { name: /try again/i })
    screen.getByRole('button', { name: 'Continue anyway' })
    expect(
      screen.queryByRole('button', { name: 'Cancel' })
    ).not.toBeInTheDocument()
  })

  it('returns to tube connections when retrying after failure', async () => {
    chainRunCommands.mockRejectedValueOnce(new Error('pressure not reached'))
    chainRunCommands.mockResolvedValueOnce([])

    render(props)

    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))

    await screen.findByText('Target vacuum pressure unmet: -120 / -500 mbar')
    fireEvent.click(screen.getByRole('button', { name: /try again/i }))

    screen.getByText('Check all tube connections are secure')
  })

  it('continues setup when the user chooses continue anyway', async () => {
    chainRunCommands.mockRejectedValueOnce(new Error('pressure not reached'))
    chainRunCommands.mockResolvedValueOnce([])

    render(props)

    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))

    await screen.findByText('Target vacuum pressure unmet: -120 / -500 mbar')
    fireEvent.click(screen.getByRole('button', { name: 'Continue anyway' }))

    expect(props.proceed).toHaveBeenCalled()
  })

  it('falls back to N/A and the commanded target when live pressure is missing', async () => {
    chainRunCommands.mockRejectedValueOnce(new Error('pressure not reached'))
    chainRunCommands.mockResolvedValueOnce([])
    props.attachedModules = [mockVacuumModule]

    render(props)

    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))

    await screen.findByText('Target vacuum pressure unmet: N/A / -500 mbar')
  })

  it('does not proceed if verification commands are still running', async () => {
    chainRunCommands.mockResolvedValueOnce([{ data: { status: 'running' } }])
    chainRunCommands.mockResolvedValueOnce([])

    render(props)

    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))

    await screen.findByText('Target vacuum pressure unmet: -120 / -500 mbar')
    expect(props.proceed).not.toHaveBeenCalled()
  })
})
