import { useState } from "react";

import { StyledText } from "../../atoms";
import { BORDERS, COLORS } from "../../helix-design-system";
import { SPACING } from "../../ui-style-constants";
import { Drawer } from "./";

import type { Meta, StoryObj } from "@storybook/react";
import type { ComponentProps, ReactNode } from "react";

const meta: Meta<typeof Drawer> = {
  title: "Helix/Molecules/ModelessModal",
  component: Drawer,
  tags: ["autodocs"],
  argTypes: {
    onClose: { action: "closed" },
    defaultWidth: { control: "number" },
    defaultHeight: { control: "number" },
  },
};

export default meta;
type Story = StoryObj<typeof Drawer>;

const SampleSpotlightContent = (): ReactNode => (
  <div>
    <div>
      <StyledText desktopStyle="bodyLargeSemiBold">Nickname</StyledText>
      <StyledText desktopStyle="bodyDefaultRegular" color={COLORS.grey60}>
        Opentrons Tough 96 Well Plate 200 µL PCR Full Skirt
      </StyledText>
    </div>

    <div
      style={{
        flex: 1,
        backgroundColor: COLORS.grey10,
        display: "flex",
        borderRadius: BORDERS.borderRadius4,
        alignItems: "center",
        justifyContent: "center",
        border: `1px dashed ${COLORS.black90}`,
        minHeight: "200px",
      }}
    >
      <StyledText desktopStyle="bodyDefaultRegular">
        [ 96 Well Plate Image Area ]
      </StyledText>
    </div>
  </div>
);

// const InteractiveTemplate = (
//   args: ComponentProps<typeof Drawer> & { onClose: () => void },
// ): ReactNode => {
//   const [isOpen, setIsOpen] = useState(true);

//   return (
//     <div
//       style={{
//         width: "100vw",
//         height: "100vh",
//         padding: SPACING.spacing24,
//         backgroundColor: COLORS.white,
//       }}
//     >
//       <StyledText desktopStyle="bodyDefaultRegular">
//         This modal is draggable and resizable
//       </StyledText>

//       {!isOpen && (
//         <button
//           onClick={() => {
//             setIsOpen(true);
//           }}
//         >
//           Open modal
//         </button>
//       )}

//       {isOpen && (
//         <Drawer
//           {...args}
//           onClose={() => {
//             args.onClose();
//             setIsOpen(false);
//           }}
//         />
//       )}
//     </div>
//   );
// };

const SimpleVersionTemplate = (
  args: ComponentProps<typeof Drawer>,
): ReactNode => {
  const [isOpen, setIsOpen] = useState(true);

  return isOpen ? (
    <Drawer
      {...args}
      onClose={() => {
        setIsOpen(false);
      }}
    />
  ) : (
    <button
      onClick={() => {
        setIsOpen(true);
      }}
      style={{ padding: SPACING.spacing16 }}
    >
      Open Drawer
    </button>
  );
};
