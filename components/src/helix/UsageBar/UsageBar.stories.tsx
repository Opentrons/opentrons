import { COLORS } from '../../helix-design-system'
import { UsageBar } from './'

import type { Meta, StoryObj } from '@storybook/react-vite'

const meta: Meta<typeof UsageBar> = {
  title: 'Helix/UsageBar',
  component: UsageBar,
  tags: ['autodocs'],
  args: {
    max: 50,
    backgroundColor: COLORS.grey20,
    segments: [
      { color: COLORS.blue50, value: 20 }, // Active
      { color: COLORS.blue30, value: 10 }, // Invited
      { color: COLORS.purple30, value: 5 }, // Pending
    ],
    'aria-label': 'User seats usage',
    'aria-valuetext': '20 active, 10 invited, 5 pending out of 50 seats',
  },
}

export default meta
type Story = StoryObj<typeof UsageBar>

export const SeatExample: Story = {
  render: args => (
    <div style={{ width: '240px', height: '50px' }}>
      <UsageBar {...args} />
    </div>
  ),
}

export const StorageBarExample: Story = {
  args: {
    max: 100,
    segments: [{ color: COLORS.blue50, value: 35 }],
    backgroundColor: COLORS.grey30,
    'aria-label': 'Storage usage',
    'aria-valuetext': '35% used, 65% available',
  },
  render: args => (
    <div style={{ width: '240px', height: '4px' }}>
      <UsageBar {...args} />
    </div>
  ),
}
