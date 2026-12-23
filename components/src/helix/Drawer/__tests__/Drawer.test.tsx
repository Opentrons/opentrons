import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, it, vi, expect } from 'vitest'

import { Drawer } from '..'

import type { ReactNode } from 'react'

const mockOnClose = vi.fn()

const SampleContent = (): ReactNode => (
  <div>
    <p>Hello</p>
  </div>
)

const SampleFooter = (): ReactNode => (
  <div>
    <button>Cancel</button>
    <button>Ok</button>
  </div>
)

describe('Drawer component', () => {
  it('render header without subtitle, body, and footer', () => {
    render(
      <Drawer isOpen onClose={mockOnClose}>
        <Drawer.Header>
          <Drawer.Title>Title</Drawer.Title>
        </Drawer.Header>
        <Drawer.Body>
          <SampleContent />
        </Drawer.Body>
        <Drawer.Footer>
          <SampleFooter />
        </Drawer.Footer>
      </Drawer>
    )

    screen.getByRole('dialog', { name: 'Title' })
    screen.getByRole('button', { name: 'Close' })
    screen.getByText('Hello')
    screen.getByRole('button', { name: 'Cancel' })
    screen.getByRole('button', { name: 'Ok' })
  })

  it('render header with subtitle, body, and footer', () => {
    render(
      <Drawer isOpen onClose={mockOnClose}>
        <Drawer.Header>
          <Drawer.Title>Title</Drawer.Title>
          <Drawer.Subtitle>Subtitle</Drawer.Subtitle>
        </Drawer.Header>
        <Drawer.Body>
          <SampleContent />
        </Drawer.Body>
        <Drawer.Footer>
          <SampleFooter />
        </Drawer.Footer>
      </Drawer>
    )

    screen.getByRole('dialog', { name: 'Title' })
    screen.getByText('Subtitle')
    screen.getByRole('button', { name: 'Close' })
    screen.getByText('Hello')
    screen.getByRole('button', { name: 'Cancel' })
    screen.getByRole('button', { name: 'Ok' })
  })

  it('when clicking close button, the mock is called', async () => {
    render(
      <Drawer isOpen onClose={mockOnClose}>
        <Drawer.Header>
          <Drawer.Title>Title</Drawer.Title>
          <Drawer.Subtitle>Subtitle</Drawer.Subtitle>
        </Drawer.Header>
        <Drawer.Body>
          <SampleContent />
        </Drawer.Body>
        <Drawer.Footer>
          <SampleFooter />
        </Drawer.Footer>
      </Drawer>
    )
    const user = userEvent.setup()

    screen.getByRole('dialog', { name: 'Title' })
    screen.getByText('Subtitle')
    const closeButton = screen.getByRole('button', { name: 'Close' })
    screen.getByText('Hello')
    screen.getByRole('button', { name: 'Cancel' })
    screen.getByRole('button', { name: 'Ok' })

    await user.click(closeButton)

    expect(mockOnClose).toHaveBeenCalled()
  })

  it('when Drawer is not open, the elements are hidden', () => {
    render(
      <Drawer isOpen={false} onClose={mockOnClose}>
        <Drawer.Header>
          <Drawer.Title>Title</Drawer.Title>
        </Drawer.Header>
        <Drawer.Body>
          <SampleContent />
        </Drawer.Body>
        <Drawer.Footer>
          <SampleFooter />
        </Drawer.Footer>
      </Drawer>
    )

    expect(
      screen.queryByRole('dialog', { name: 'Title' })
    ).not.toBeInTheDocument()
    expect(screen.queryByRole('dialog', { hidden: true })).toHaveAttribute(
      'aria-hidden',
      'true'
    )
    expect(
      screen.queryByRole('button', { name: 'Close' })
    ).not.toBeInTheDocument()
    expect(
      screen.getByText('Hello').closest('[aria-hidden="true"]')
    ).toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: 'Cancel' })
    ).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Ok' })).not.toBeInTheDocument()
  })
})
