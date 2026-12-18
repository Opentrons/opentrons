/**
 * Standalone protocol visualization from protocol analysis.
 */
export type {
  CompletedProtocolAnalysis,
  ProtocolAnalysisOutput,
} from '@opentrons/shared-data'

export { AnnotatedSteps } from './organisms/AnnotatedSteps'

export type { GroupedCommands, LeafNode } from './types'

export { SlotDetailsEmptyState } from './molecules/SlotDetailsEmptyState'

export { ProtocolVisualization } from './organisms/VisualizerContainer'
export { registerProtocolVisualizationI18n } from './i18n'

/** 3D deck view. Loads three.js lazily, so importing this package stays cheap. */
export { LazyDeck3DView as Deck3DView } from './organisms/Deck3D/LazyDeck3DView'
export type { Deck3DViewProps } from './organisms/Deck3D'
/** The props a 3D view receives. Pass a custom view through `renderDeck3D`. */
export type { Visualizer3DProps } from './organisms/Deck3D/contract'

/** Step numbers shown in the detail card, computed the same way the 3D view plays them. */
export { computeStepSceneInfo } from './organisms/Deck3D/geometry/sceneInfo'
export type { StepSceneInfo } from './organisms/Deck3D/geometry/sceneInfo'
export { SceneInfoReadout } from './organisms/StepDetailContainer/SceneInfoReadout'
