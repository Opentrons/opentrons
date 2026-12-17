import { Chip as ChipComponent } from ".";
import { customViewports } from "../../../../.storybook/preview";
import { COLORS } from "../../helix-design-system";
import { Flex, STYLE_PROPS } from "../../primitives";
import { SPACING, VIEWPORT } from "../../ui-style-constants";

import type { Meta, StoryObj } from "@storybook/react";

const meta: Meta<typeof ChipComponent> = {
  title: "Helix/Atoms/Chip",
  argTypes: {
    // Disable all StyleProps
    ...Object.fromEntries(
      [...STYLE_PROPS, "as", "ref", "theme", "forwardedAs"].map((prop) => [
        prop,
        { table: { disable: true } },
      ]),
    ),
    type: {
      options: ["error", "info", "neutral", "success", "warning"],
      control: {
        type: "select",
      },
    },
    variant: {
      options: ["filled", "outlined", "ghost"],
      control: {
        type: "select",
      },
    },
    hasIcon: {
      control: {
        type: "boolean",
      },
    },
    chipSize: {
      options: ["medium", "small"],
      control: {
        type: "select",
      },
    },
    iconName: {
      options: ["connection-status", "ot-check", "ot-alert"],
      control: {
        type: "select",
      },
    },
  },
  component: ChipComponent,
  viewport: {
    options: [VIEWPORT.touchScreenViewport, customViewports],
  },
  decorators: [
    (Story) => (
      <Flex
        padding={SPACING.spacing16}
        backgroundColor={COLORS.grey50}
        width="59rem"
      >
        <Story />
      </Flex>
    ),
  ],
};

export default meta;
type Story = StoryObj<typeof ChipComponent>;

export const Chip: Story = {
  args: {
    type: "success",
    text: "Chip component",
    hasIcon: true,
    chipSize: "medium",
    variant: "filled",
  },
};

export const Outlined: Story = {
  args: {
    type: "success",
    text: "Chip component",
    hasIcon: true,
    chipSize: "medium",
    variant: "outlined",
  },
};
