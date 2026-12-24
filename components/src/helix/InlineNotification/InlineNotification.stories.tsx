import { customViewports } from '../../../../.storybook/preview'
import { VIEWPORT } from '../../ui-style-constants'
import { InlineNotification } from './index'

import type { Meta, Story } from '@storybook/react-vite'
import type * as React from 'react'

export default {
  title: 'Helix/Atoms/InlineNotification',
  argTypes: {
    hug: {
      control: {
        type: 'boolean',
      },
      defaultValue: false,
    },
    type: {
      options: ['alert', 'error', 'neutral', 'success'],
      control: {
        type: 'select',
      },
      defaultValue: 'success',
    },
    onCloseClick: {
      control: {
        type: 'boolean',
      },
      defaultValue: true,
    },
    hasMessage: {
      control: {
        type: 'boolean',
      },
      defaultValue: true,
    },
    message: {
      control: {
        type: 'text',
      },
      if: { arg: 'hasMessage' },
    },
    hasLink: {
      control: {
        type: 'boolean',
      },
      defaultValue: false,
    },
    linkText: {
      control: {
        type: 'text',
      },
      if: { arg: 'hasLink' },
    },
  },
  viewport: {
    options: [VIEWPORT.touchScreenViewport, customViewports],
  },
} as Meta

export interface WrapperProps extends React.ComponentProps<
  typeof InlineNotification
> {
  hasMessage: boolean
  hasLink: boolean
}

function Wrapper(props: WrapperProps): React.ReactNode {
  return (
    <InlineNotification
      {...props}
      onCloseClick={
        props.onCloseClick
          ? () => {
              console.log('Close clicked')
            }
          : undefined
      }
      message={props.hasMessage ? props.message : undefined}
      linkText={props.hasLink ? props.linkText : undefined}
      onLinkClick={
        props.hasLink
          ? () => {
              console.log('Link clicked')
            }
          : undefined
      }
    />
  )
}

const Template: Story<React.ComponentProps<typeof Wrapper>> = args => (
  <Wrapper {...args} />
)

export const InlineNotificationComponent = Template.bind({})
InlineNotificationComponent.args = {
  heading: 'awesome',
  message: 'you did it',
  type: 'success',
  hasMessage: true,
  hasLink: false,
}

export const InlineNotificationWithLink = Template.bind({})
InlineNotificationWithLink.args = {
  heading: 'Something has happened',
  message: 'Here is an alert about it',
  type: 'neutral',
  hasMessage: true,
  hasLink: true,
  linkText: 'Link',
}
