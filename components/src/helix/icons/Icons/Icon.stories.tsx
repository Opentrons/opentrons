import { Flex, STYLE_PROPS } from '../../../primitives'
import { SPACING } from '../../../ui-style-constants'
import { Icon as IconComponent } from './Icon'
import { ICON_DATA_BY_NAME } from './icon-data'

import type { Meta, StoryObj } from '@storybook/react-vite'

const meta: Meta<typeof IconComponent> = {
  title: 'Helix/Atoms/Icon',
  component: IconComponent,
  argTypes: {
    // Disable all StyleProps
    ...Object.fromEntries(
      [...STYLE_PROPS, 'as', 'ref', 'theme', 'forwardedAs'].map(prop => [
        prop,
        { table: { disable: true } },
      ])
    ),
    name: {
      options: Object.keys(ICON_DATA_BY_NAME),
      control: {
        type: 'select',
      },
    },
  },
  decorators: [
    Story => (
      <Flex padding={SPACING.spacing16}>
        <Story />
      </Flex>
    ),
  ],
}

export default meta

type Story = StoryObj<typeof IconComponent>

export const Icon: Story = {
  args: {
    name: 'alert',
    spin: false,
    size: '4rem',
  },
}
