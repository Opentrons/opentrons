import { action } from 'storybook/actions'

import { ProtocolDropTipModal } from './ProtocolDropTipModal'

import type { Meta, StoryObj } from '@storybook/react-vite'

const meta: Meta<typeof ProtocolDropTipModal> = {
  title: 'App/Organisms/ProtocolDropTipModal',
  component: ProtocolDropTipModal,
}

export default meta

type Story = StoryObj<typeof ProtocolDropTipModal>

const defaultHandlers = {
  onSkip: action('onSkip'),
  onBeginRemoval: action('onBeginRemoval'),
}

export const Default: Story = {
  args: {
    mount: 'left',
    isPressed: false,
    ...defaultHandlers,
  },
}

export const Pressed: Story = {
  args: {
    mount: 'left',
    isPressed: true,
    ...defaultHandlers,
  },
}
