import { screen, render, within } from '@testing-library/react'
import { describe, it, expect } from 'vitest'

import { UsageBar } from '..'

describe('UsageBar component', () => {
  it('renders meter with default max (100) and accessibility attributes', () => {
    render(
      <UsageBar
        segments={[{ color: '#0066ff', value: 40 }]}
        backgroundColor="#e0e0e0"
        aria-label="Storage usage"
        aria-valuetext="40% used, 60% available"
      />
    )

    const meter = screen.getByRole('meter', { name: 'Storage usage' })
    expect(meter).toBeInTheDocument()
    expect(meter).toHaveAttribute('aria-valuemin', '0')
    expect(meter).toHaveAttribute('aria-valuemax', '100')
    expect(meter).toHaveAttribute('aria-valuenow', '40')
    expect(meter).toHaveAttribute('aria-valuetext', '40% used, 60% available')
    expect(meter).toHaveStyle({ backgroundColor: '#e0e0e0' })
  })

  it('omits aria-valuetext when not provided', () => {
    render(
      <UsageBar
        segments={[{ color: '#0066ff', value: 25 }]}
        backgroundColor="#e0e0e0"
        aria-label="Storage usage"
      />
    )

    const meter = screen.getByRole('meter', { name: 'Storage usage' })
    expect(meter).not.toHaveAttribute('aria-valuetext')
  })

  it('renders multiple segments with calculated widths and colors based on max', () => {
    render(
      <UsageBar
        max={50}
        segments={[
          { color: '#0066ff', value: 20 }, // 40%
          { color: '#99c2ff', value: 10 }, // 20%
          { color: '#cc99ff', value: 5 }, // 10%
        ]}
        backgroundColor="#f0f0f0"
        aria-label="User seats"
      />
    )

    const meter = screen.getByRole('meter', { name: 'User seats' })
    expect(meter).toHaveAttribute('aria-valuemax', '50')
    expect(meter).toHaveAttribute('aria-valuenow', '35')

    const segments = within(meter).getAllByRole('generic')
    expect(segments).toHaveLength(3)
    expect(segments[0]).toHaveStyle({
      width: '40%',
      backgroundColor: '#0066ff',
    })
    expect(segments[1]).toHaveStyle({
      width: '20%',
      backgroundColor: '#99c2ff',
    })
    expect(segments[2]).toHaveStyle({
      width: '10%',
      backgroundColor: '#cc99ff',
    })
  })

  it('safely handles negative values and max of 0', () => {
    const { rerender } = render(
      <UsageBar
        max={100}
        segments={[{ color: '#0066ff', value: -20 }]}
        backgroundColor="#e0e0e0"
        aria-label="Negative value"
      />
    )

    const meter = screen.getByRole('meter', { name: 'Negative value' })
    expect(meter).toHaveAttribute('aria-valuenow', '0')
    expect(within(meter).queryAllByRole('generic')).toHaveLength(0)

    rerender(
      <UsageBar
        max={0}
        segments={[{ color: '#0066ff', value: 20 }]}
        backgroundColor="#e0e0e0"
        aria-label="Zero max"
      />
    )

    expect(meter).toHaveAttribute('aria-valuemax', '0')
    expect(meter).toHaveAttribute('aria-valuenow', '0')
    expect(within(meter).queryAllByRole('generic')).toHaveLength(0)
  })
})
