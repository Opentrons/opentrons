import { customViewports } from '../../../../.storybook/preview'
import { STYLE_PROPS } from '../../primitives'
import { VIEWPORT } from '../../ui-style-constants'
import { MenuItem as MenuItemComponent } from './MenuItem'

import type { Meta, StoryObj } from '@storybook/react-vite'

const meta: Meta<typeof MenuItemComponent> = {
  title: 'Helix/Atoms/MenuItem',
  component: MenuItemComponent,
  viewport: {
    options: [VIEWPORT.touchScreenViewport, customViewports],
  },
  argTypes: {
    // Disable all StyleProps
    ...Object.fromEntries(
      [...STYLE_PROPS, 'as', 'ref', 'theme', 'forwardedAs'].map(prop => [
        prop,
        { table: { disable: true } },
      ])
    ),
  },
}
export default meta

type Story = StoryObj<typeof MenuItemComponent>

export const MenuItem: Story = {
  args: {
    children: 'Example menu btn',
    disabled: false,
  },
}
