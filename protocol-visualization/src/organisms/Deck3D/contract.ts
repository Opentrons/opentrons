import type { Liquid, RobotType, RunTimeCommand } from '@opentrons/shared-data'
import type { InvariantContext } from '@opentrons/step-generation'

/**
 * Props for the 3D deck view. This is the whole interface between the 3D scene
 * and the host app. Keep it narrow so the scene can move to another package
 * without pulling in the 2D visualizer.
 *
 * The scene reads only these inputs. It never reaches into the host's state.
 * Playback is driven by the host through `isPlaying` and `onStepAdvance`, so
 * the host owns the selected step and the scene owns how long each step takes.
 */
export interface Visualizer3DProps {
  /** Full command list, including load commands, same as the 2D view input. */
  commands: RunTimeCommand[]
  /** Index into `commands` of the selected step, or -1 for none. */
  currentCommandIndex: number
  /** Labware, module, and pipette entities, as built for the 2D view. */
  invariantContext: InvariantContext
  /** Only Flex is supported. Other robots render a notice. */
  robotType: RobotType
  /** Liquid definitions, used for well colors. */
  liquids: Liquid[]
  /** When true, the scene advances itself through `onStepAdvance`. */
  isPlaying: boolean
  /** Playback speed. 1000 means real time, 250 means 4x, and so on. */
  milliSecondsPerFrame: number
  /**
   * Slot in spotlight. Controlled when provided. When omitted, the scene keeps
   * its own spotlight state.
   */
  selectedSlot?: string | null
  /** Called when the user spotlights or clears a slot in the scene. */
  onSelectSlot?: (slotId: string | null) => void
  /**
   * Called when a step's motion finishes during playback. The host should move
   * to the next command. Without it, playback does not advance.
   */
  onStepAdvance?: () => void
  /** Where GLB assets are served from. Missing assets fall back to procedural geometry. */
  assetBaseUrl?: string
}
