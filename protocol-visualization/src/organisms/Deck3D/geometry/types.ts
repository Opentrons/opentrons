import type {
  NozzleConfigurationStyle,
  PrimaryNozzleConfigurationStyle,
} from '@opentrons/shared-data'
import type { ActiveOp } from './motion'

/**
 * Deck coordinates in millimeters, using the same convention as shared-data:
 * origin at the front-left-bottom of the deck, +x to the right, +y toward the
 * back of the robot, +z up.
 */
export interface Vec3 {
  x: number
  y: number
  z: number
}

export interface WellVisual {
  volumeUl: number
  color: string | null
}

export interface LabwareVisual {
  /** Labware origin in deck coordinates (see shared-data computeLabwareOrigin). */
  origin: Vec3
  /** Deck slot the labware stack ultimately sits in. Used for spotlighting. */
  slotId: string
  /** Module the labware sits on, if any. */
  moduleId: string | null
  /** Only wells that currently hold liquid are present. */
  wells: Record<string, WellVisual>
  /** Only present for tip racks. True when the tip is physically in the well. */
  tipPresent: Record<string, boolean> | null
}

export interface ModuleVisual {
  slotId: string
  /** 0 = closed, 1 = fully open. */
  lidOpen: number
  /** 0 = closed, 1 = fully open (heater-shaker latch). */
  latchOpen: number
  /** Shake speed in RPM. 0 when not shaking. */
  shakeRpm: number
  /** 0 = off, 1 = heating or cooling toward a target. */
  heated: number
  /** 0 = disengaged, 1 = engaged (magnetic module). */
  magnetEngaged: number
}

export interface PipetteVisual {
  /** Mount the pipette sits on. Null when the mount is not left or right. */
  mount: 'left' | 'right' | null
  hasTip: boolean
  /** Active nozzle configuration style (undefined means ALL nozzles). */
  nozzles?: NozzleConfigurationStyle
  /** Primary nozzle for partial tip pickup configurations. */
  primaryNozzle?: PrimaryNozzleConfigurationStyle
  /** Critical point (nozzle end) in deck coordinates. Null before the first move. */
  position: Vec3 | null
  /** Liquid held by each channel, in uL. Zero when no tip or nothing aspirated. */
  volumePerTipUl: number
  /** Dominant display color of the liquid currently held in the tips, if any. */
  liquidColor: string | null
}

export interface ScenePose {
  labware: Record<string, LabwareVisual>
  modules: Record<string, ModuleVisual>
  pipettes: Record<string, PipetteVisual>
  /** Pipette executing the active command, if any. */
  activePipetteId: string | null
  /** Gantry carriage XY (left-mount reference) in deck mm, if any instrument has moved. */
  gantryXY: { x: number; y: number } | null
  /** Labware currently held by the gripper, if a gripper moveLabware is the active command. */
  gripperLabwareId: string | null
  /** What the active command is doing. Drives mix wobble and tip actions. */
  activeOp: ActiveOp
}

export const EMPTY_POSE: ScenePose = {
  labware: {},
  modules: {},
  pipettes: {},
  activePipetteId: null,
  gantryXY: null,
  gripperLabwareId: null,
  activeOp: { kind: 'none' },
}
