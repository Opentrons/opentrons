import { Box3D } from './Box3D'
import { SCENE_COLORS } from './sceneStyle'

import type { Vec3 } from '../geometry/types'

/** Hover highlight over a deck slot's footprint, drawn just above the deck. */
export function SlotHighlight(props: { min: Vec3; max: Vec3 }): JSX.Element {
  const { min, max } = props
  return (
    <Box3D
      min={{ x: min.x, y: min.y, z: min.z + 0.5 }}
      size={{ x: max.x - min.x, y: max.y - min.y, z: 1 }}
      color={SCENE_COLORS.slotHover}
      opacity={0.3}
      outlineColor={SCENE_COLORS.slotHover}
    />
  )
}
