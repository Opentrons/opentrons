import { FormProvider, useForm } from 'react-hook-form'
import { fireEvent, screen, waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { renderWithProviders } from '/ai-client/__testing-utils__'
import {
  OPENTRONS_FLEX,
  ROBOT_FIELD_NAME,
} from '/ai-client/components/organisms/InstrumentsSection'
import { i18n } from '/ai-client/i18n'

import { ModulesAndFixturesSection } from '..'

const TestFormProviderComponent = ({
  robotType,
}: {
  robotType?: string
} = {}) => {
  const methods = useForm({
    defaultValues: {
      modules: [],
      ...(robotType != null ? { instruments: { robot: robotType } } : {}),
    },
  })

  return (
    <FormProvider {...methods}>
      <ModulesAndFixturesSection />

      <p>{`form is ${methods.formState.isValid ? 'valid' : 'invalid'}`}</p>
      <p>{`robot: ${methods.watch(ROBOT_FIELD_NAME) ?? 'unset'}`}</p>
    </FormProvider>
  )
}

const render = (
  robotType?: string
): ReturnType<typeof renderWithProviders> => {
  return renderWithProviders(
    <TestFormProviderComponent robotType={robotType} />,
    {
      i18nInstance: i18n,
    }
  )
}

describe('ModulesSection', () => {
  it('should render modules buttons and no modules added yet', async () => {
    render()

    expect(screen.getByText('No modules added yet')).toBeInTheDocument()
  })

  it('should render a list item with the selected module if user clicks the module button', () => {
    render()

    const moduleButton = screen.getByText('Heater-Shaker Module GEN1')
    fireEvent.click(moduleButton)

    expect(screen.getAllByText('Heater-Shaker Module GEN1').length).toBe(2)
    expect(screen.queryByText('No modules added yet')).not.toBeInTheDocument()
  })

  it('should render multiple list items with the selected modules if user clicks multiple module buttons', () => {
    render()

    const moduleButton1 = screen.getByText('Heater-Shaker Module GEN1')
    fireEvent.click(moduleButton1)

    const moduleButton2 = screen.getByText('Temperature Module GEN2')
    fireEvent.click(moduleButton2)

    expect(screen.getAllByText('Heater-Shaker Module GEN1').length).toBe(2)
    expect(screen.getAllByText('Temperature Module GEN2').length).toBe(2)
  })

  it('should remove the module list item if user clicks the remove link', () => {
    render()

    const moduleButton = screen.getByText('Heater-Shaker Module GEN1')
    fireEvent.click(moduleButton)

    expect(screen.getAllByText('Heater-Shaker Module GEN1').length).toBe(2)

    const removeLink = screen.getByText('remove')
    fireEvent.click(removeLink)

    expect(screen.getAllByText('Heater-Shaker Module GEN1').length).toBe(1)
  })

  it('should render with form state valid, modules are not required', async () => {
    render()

    await waitFor(() => {
      expect(screen.getByText('form is valid')).toBeInTheDocument()
    })
  })

  it('should render and select Vacuum Module GEN1 for Flex', () => {
    render(OPENTRONS_FLEX)

    const vacuumModuleButton = screen.getByText('Vacuum Module GEN1')
    fireEvent.click(vacuumModuleButton)

    expect(screen.getAllByText('Vacuum Module GEN1').length).toBe(2)
    expect(screen.queryByText('No modules added yet')).not.toBeInTheDocument()
  })
})
