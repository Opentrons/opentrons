import { useState } from "react";

import { StyledText } from "../../atoms";
import { SPACING } from "../../ui-style-constants";
import { Drawer } from "./";

import type { Meta, StoryObj } from "@storybook/react";
import type { ComponentProps, ReactNode } from "react";

const meta: Meta<typeof Drawer> = {
  title: "Helix/Drawer",
  component: Drawer,
  subcomponents: {
    Header: Drawer.Header,
    Title: Drawer.Title,
    Subtitle: Drawer.Subtitle,
    Body: Drawer.Body,
    Footer: Drawer.Footer,
  },
  tags: ["autodocs"],
  argTypes: {
    onClose: { action: "closed" },
    isOpen: { control: "boolean" },
  },
};

export default meta;
type Story = StoryObj<typeof Drawer>;

const SampleContent = (): ReactNode => (
  <div>
    <StyledText desktopStyle="bodyLargeSemiBold">Hello</StyledText>
    <StyledText desktopStyle="bodyDefaultRegular">
      This is Drawer component
    </StyledText>
  </div>
);

const DefaultTemplate = (args: ComponentProps<typeof Drawer>): ReactNode => {
  const [isOpen, setIsOpen] = useState(args.isOpen ?? true);

  const handleClose = (): void => {
    setIsOpen(false);
    args.onClose();
  };

  return (
    <>
      <button
        type="button"
        onClick={() => {
          setIsOpen(true);
        }}
        style={{ padding: SPACING.spacing16 }}
      >
        Open Drawer
      </button>

      <Drawer {...args} isOpen={isOpen} onClose={handleClose}>
        <Drawer.Header>
          <Drawer.Title>Title</Drawer.Title>
          <Drawer.Subtitle>Subtitle</Drawer.Subtitle>
        </Drawer.Header>
        <Drawer.Body>
          <SampleContent />
        </Drawer.Body>
      </Drawer>
    </>
  );
};

export const Default: Story = {
  args: {
    isOpen: true,
  },
  render: (args) => <DefaultTemplate {...args} />,
};

const WithFooterTemplate = (args: ComponentProps<typeof Drawer>): ReactNode => {
  const [isOpen, setIsOpen] = useState(args.isOpen ?? true);

  const handleClose = (): void => {
    setIsOpen(false);
    args.onClose();
  };

  return (
    <>
      <button
        type="button"
        onClick={() => {
          setIsOpen(true);
        }}
        style={{ padding: SPACING.spacing16 }}
      >
        Open Drawer with Footer
      </button>

      <Drawer {...args} isOpen={isOpen} onClose={handleClose}>
        <Drawer.Header>
          <Drawer.Title>Title</Drawer.Title>
          <Drawer.Subtitle>Subtitle</Drawer.Subtitle>
        </Drawer.Header>
        <Drawer.Body>
          <SampleContent />
        </Drawer.Body>
        <Drawer.Footer>
          <button type="button" onClick={handleClose}>
            Cancel
          </button>
          <button type="button" onClick={handleClose}>
            Confirm
          </button>
        </Drawer.Footer>
      </Drawer>
    </>
  );
};

export const WithFooter: Story = {
  args: {
    isOpen: true,
  },
  render: (args) => <WithFooterTemplate {...args} />,
};

const MultiStepTemplate = (args: ComponentProps<typeof Drawer>): ReactNode => {
  const [isOpen, setIsOpen] = useState(args.isOpen ?? true);
  const [step, setStep] = useState(1);
  const totalSteps = 2;

  const handleClose = (): void => {
    setIsOpen(false);
    args.onClose();
  };

  return (
    <>
      <button
        type="button"
        onClick={() => {
          setStep(1);
          setIsOpen(true);
        }}
        style={{ padding: SPACING.spacing16 }}
      >
        Open Multi-Step Drawer
      </button>

      <Drawer {...args} isOpen={isOpen} onClose={handleClose}>
        <Drawer.Header>
          <Drawer.Subtitle>
            Step {step} / {totalSteps}
          </Drawer.Subtitle>
          <Drawer.Title>
            {step === 1 ? "First Step Title" : "Second Step Title"}
          </Drawer.Title>
        </Drawer.Header>

        <Drawer.Body>
          {step === 1 ? (
            <StyledText desktopStyle="bodyDefaultRegular">
              Content for Step 1
            </StyledText>
          ) : (
            <StyledText desktopStyle="bodyDefaultRegular">
              Content for Step 2
            </StyledText>
          )}
        </Drawer.Body>

        <Drawer.Footer>
          {step > 1 && (
            <button
              type="button"
              onClick={() => {
                setStep((prev) => prev - 1);
              }}
            >
              Back
            </button>
          )}
          {step < totalSteps ? (
            <button
              type="button"
              onClick={() => {
                setStep((prev) => prev + 1);
              }}
            >
              Next
            </button>
          ) : (
            <button type="button" onClick={handleClose}>
              Finish
            </button>
          )}
        </Drawer.Footer>
      </Drawer>
    </>
  );
};

export const MultiStep: Story = {
  args: {
    isOpen: true,
  },
  render: (args) => <MultiStepTemplate {...args} />,
};
