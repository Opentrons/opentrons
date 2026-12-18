/** Height of the gantry beam above the deck, in mm. Matches Flex top-level CAD (center 350.5 mm). */
export const GANTRY_Z_MM = 350

/** Y offset of the gantry X-rail behind the left-mount nozzle axis, in mm. */
export const GANTRY_RAIL_Y_OFFSET_MM = 45

/** Length of a tip below the pipette critical point, in mm. Approximate. */
export const TIP_LENGTH_MM = 60

/** Where an inactive or parked pipette sits in Z, in deck mm. */
export const PARKED_PIPETTE_Z_MM = 200

/** Height of the bottom of the gripper paddles above the deck when idle (Flex spec: 162 mm). */
export const GRIPPER_IDLE_Z_MM = 162

/** How high a labware is lifted during a moveLabware, in mm. Shared by labware and gripper. */
export const LABWARE_LIFT_MM = 40

/** Flex stacker body height. The real stacker is tall; this is an approximate envelope. */
export const STACKER_BODY_HEIGHT_MM = 330

export const SCENE_COLORS = {
  background: '#f1f3f6',
  frame: '#464c56',
  deck: '#d8dde3',
  deckBase: '#3d434c',
  deckClipBlue: '#4a88bd',
  slot: '#d2d8e0',
  slotEdge: '#7d8794',
  slotHover: '#5b8cff',
  fixtureDark: '#3b414a',
  fixtureLight: '#cfd5dd',
  post: '#9aa3af',
  gantry: '#d4dae2',
  gantryAccent: '#4fa3d9',
  labwarePlate: '#e6eaef',
  labwareEdge: '#9aa3ad',
  well: '#7e8894',
  tip: '#dce2e8',
  liquidDefault: '#4f8cff',
  pipetteBody: '#d4dae1',
  pipetteFaceplate: '#323841',
  pipetteNozzle: '#262b33',
  gripper: '#cfd5dd',
  gripperJaw: '#323841',
  moduleThermocycler: '#3e444e',
  moduleThermocyclerLid: '#cfd5dc',
  moduleThermocyclerPad: '#9b5757',
  moduleHeaterShaker: '#cfd5dc',
  moduleHeaterShakerTop: '#3b414b',
  moduleTemperature: '#c7d3dc',
  moduleMagnetic: '#c9ced6',
  moduleMagneticCollar: '#3e444e',
  moduleMagneticPost: '#b7b0a2',
  moduleAbsorbance: '#cfd5dc',
  moduleAbsorbanceLid: '#3a404a',
  moduleStacker: '#d2d7dd',
  moduleStackerShuttle: '#58606c',
  heatTint: '#ff8a65',
  magnetTint: '#5b8cff',
} as const
