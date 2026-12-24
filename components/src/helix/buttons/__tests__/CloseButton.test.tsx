import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { vi, describe, it, expect } from 'vitest'

import { CloseButton } from '../CloseButton'

const mockOnClose = vi.fn()

describe('CloseButton component', () => {
  it('CloseButton button is rendered', () => {
    render(<CloseButton onClose={mockOnClose} />)

    screen.getByRole('button', { name: 'Close' })
  })

  it('when clicking, mock function is called', async () => {
    const user = userEvent.setup()
    render(<CloseButton onClose={mockOnClose} />)
    const closeButton = screen.getByRole('button', { name: 'Close' })
    await user.click(closeButton)
    expect(mockOnClose).toHaveBeenCalled()
  })
})
