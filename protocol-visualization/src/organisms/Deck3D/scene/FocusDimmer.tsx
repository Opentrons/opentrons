import { useEffect } from 'react'
import { useThree } from '@react-three/fiber'
import { Mesh } from 'three'

import type { Material, Object3D } from 'three'

/** Opacity of scene objects outside the spotlit slot. */
const DIMMED_OPACITY = 0.12

interface StoredMaterialState {
  opacity: number
  transparent: boolean
  depthWrite: boolean
}

/** Nearest slot id on the object or its ancestors. */
function findSlotId(object: Object3D): string | null {
  let current: Object3D | null = object
  while (current != null) {
    const slotId: unknown = current.userData?.slotId
    if (typeof slotId === 'string') return slotId
    current = current.parent
  }
  return null
}

const storedStates = new WeakMap<Material, StoredMaterialState>()

function dimMaterial(material: Material): void {
  if (!storedStates.has(material)) {
    storedStates.set(material, {
      opacity: material.opacity,
      transparent: material.transparent,
      depthWrite: material.depthWrite,
    })
  }
  material.transparent = true
  material.opacity = DIMMED_OPACITY
  material.depthWrite = false
  material.needsUpdate = true
}

function restoreMaterial(material: Material): void {
  const stored = storedStates.get(material)
  if (stored == null) return
  material.opacity = stored.opacity
  material.transparent = stored.transparent
  material.depthWrite = stored.depthWrite
  material.needsUpdate = true
}

/**
 * Dims every slot-owned object except the one in the spotlight. Slot ownership
 * comes from `userData.slotId` on scene objects. Running this on each focus
 * change keeps the spotlight cheap, and it restores materials when focus clears.
 */
export function FocusDimmer(props: {
  focusedSlot: string | null
  deckKey: number
}): null {
  const { focusedSlot, deckKey } = props
  const scene = useThree(state => state.scene)

  useEffect(() => {
    scene.traverse(object => {
      if (!(object instanceof Mesh)) return
      const slotId = findSlotId(object)
      if (slotId == null) return
      const materials = Array.isArray(object.material)
        ? object.material
        : [object.material]
      const dim = focusedSlot != null && slotId !== focusedSlot
      materials.forEach(material => {
        if (dim) dimMaterial(material)
        else restoreMaterial(material)
      })
    })
  }, [scene, focusedSlot, deckKey])

  return null
}
