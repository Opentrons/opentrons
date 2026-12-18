/* oxlint-disable react/no-unknown-property -- react-three-fiber scene graph uses three.js intrinsic elements (boxGeometry, meshStandardMaterial, ...) */
import { useEffect, useRef } from 'react'
import { useFrame } from '@react-three/fiber'

import {
  getAddressableAreaFromSlotId,
  getPositionFromSlotId,
  isAddressableAreaStandardSlot,
} from '@opentrons/shared-data'

import { deckBoxToScene, deckToScene } from '../geometry/math'
import { Box3D } from './Box3D'
import {
  GANTRY_RAIL_Y_OFFSET_MM,
  GANTRY_Z_MM,
  SCENE_COLORS,
} from './sceneStyle'
import { getStepGantryState } from './tween'

import type { BufferGeometry, Group, Mesh } from 'three'
import type { DeckDefinition } from '@opentrons/shared-data'
import type { InvariantContext } from '@opentrons/step-generation'
import type { CadMaterialOptions } from '../assets/cadAssets'
import type { Vec3 } from '../geometry/types'
import type { SceneTweenRef } from './tween'

import { CAD_ASSET_IDS, DECK_FRAME_ROTATION } from '../assets/cadAssets'
import { useCadInstance } from '../assets/useCadInstance'

const DECK_MATERIAL_OPTIONS: CadMaterialOptions = {
  preset: 'aluminum',
  resolveNodeStyle: mesh => {
    const upper = mesh.name.toUpperCase()
    if (upper.includes('TRASH BIN') && !upper.includes('PLATE')) {
      return { color: SCENE_COLORS.fixtureDark, preset: 'matte' }
    }
    return null
  },
}

const FRAME_MATERIAL_OPTIONS: CadMaterialOptions = {
  preset: 'matte',
}

const FALLBACK_SLOT_X_MM = 128
const FALLBACK_SLOT_Y_MM = 86
const CLIP_Z_THRESHOLD_MM = 0.5
const CLIP_SLOT_MARGIN_MM = 8
const FRAME_SHELL_OPACITY = 0.12
const POST_SIZE_MM = 20
const POST_OFFSET_MM = 14
const GANTRY_DEPTH_MM = 40
const TRASH_HEIGHT_MM = 55
const WASTE_CHUTE_HEIGHT_MM = 110
const STAGING_LEDGE_MM = 8
/** Slot whose trash bin is modelled in the deck GLB (the Flex default). */
const CAD_TRASH_SLOT_ID = 'A3'

interface SlotBox {
  min: Vec3
  size: { x: number; y: number; z: number }
}

/**
 * Footprint of a deck slot by id, including non-standard cutouts such as trash
 * bins and waste chutes that are not returned by standard-slot filters.
 */
function getSlotBox(
  slotId: string,
  deckDefinition: DeckDefinition
): SlotBox | null {
  const origin = getPositionFromSlotId(slotId, deckDefinition)
  if (origin == null) return null
  const area = getAddressableAreaFromSlotId(slotId, deckDefinition)
  return {
    min: { x: origin[0], y: origin[1], z: origin[2] ?? 0 },
    size: {
      x: area?.boundingBox.xDimension ?? FALLBACK_SLOT_X_MM,
      y: area?.boundingBox.yDimension ?? FALLBACK_SLOT_Y_MM,
      z: 0,
    },
  }
}

interface DeckChassisProps {
  deckDefinition: DeckDefinition
  invariantContext: InvariantContext
  /** Slots currently occupied by a module; deck clips are hidden in these slots. */
  moduleSlotIds: string[]
  tween: SceneTweenRef
  onFocusSlot: (slotId: string) => void
  onHoverSlot: (slotId: string | null) => void
}

/**
 * Builds a cloned BufferGeometry with deck-clip triangles (z > 0.5 mm in deck
 * frame) omitted wherever they fall within an occupied module slot's footprint.
 */
function withoutClipsInSlots(
  source: BufferGeometry,
  slotBoxes: SlotBox[]
): BufferGeometry {
  const cloned = source.clone()
  const pos = cloned.getAttribute('position')
  if (pos == null) return cloned

  const srcIndex = cloned.getIndex()
  const triCount = srcIndex != null ? srcIndex.count / 3 : pos.count / 3
  const kept: number[] = []

  for (let t = 0; t < triCount; t++) {
    const i0 = srcIndex != null ? srcIndex.getX(t * 3) : t * 3
    const i1 = srcIndex != null ? srcIndex.getX(t * 3 + 1) : t * 3 + 1
    const i2 = srcIndex != null ? srcIndex.getX(t * 3 + 2) : t * 3 + 2

    const maxZ = Math.max(pos.getZ(i0), pos.getZ(i1), pos.getZ(i2))
    if (maxZ > CLIP_Z_THRESHOLD_MM) {
      const cx = (pos.getX(i0) + pos.getX(i1) + pos.getX(i2)) / 3
      const cy = (pos.getY(i0) + pos.getY(i1) + pos.getY(i2)) / 3
      const inModuleSlot = slotBoxes.some(
        box =>
          cx >= box.min.x - CLIP_SLOT_MARGIN_MM &&
          cx <= box.min.x + box.size.x + CLIP_SLOT_MARGIN_MM &&
          cy >= box.min.y - CLIP_SLOT_MARGIN_MM &&
          cy <= box.min.y + box.size.y + CLIP_SLOT_MARGIN_MM
      )
      if (inModuleSlot) continue
    }
    kept.push(i0, i1, i2)
  }

  cloned.setIndex(kept)
  return cloned
}

export function DeckChassis(props: DeckChassisProps): JSX.Element {
  const {
    deckDefinition,
    invariantContext,
    moduleSlotIds,
    tween,
    onFocusSlot,
    onHoverSlot,
  } = props
  // The GLB deck replaces the slab, the standard slot tops, and the default trash bin.
  const deckModel = useCadInstance(
    CAD_ASSET_IDS.deck,
    SCENE_COLORS.deck,
    DECK_MATERIAL_OPTIONS
  )
  const hasDeckModel = deckModel != null
  // Hide deck clips in slots occupied by modules.
  useEffect(() => {
    if (deckModel == null) return
    const moduleBoxes = moduleSlotIds
      .map(slotId => getSlotBox(slotId, deckDefinition))
      .filter((box): box is SlotBox => box != null)
    if (moduleBoxes.length === 0) return

    const originals: Array<{
      mesh: Mesh
      geometry: BufferGeometry
      filtered: BufferGeometry
    }> = []
    deckModel.object.traverse(node => {
      const mesh = node as Mesh
      if (!mesh.isMesh) return
      // Leave the trash bin mesh untouched; only strip clips from the deck plate.
      if (
        mesh.name.toUpperCase().includes('TRASH BIN') &&
        !mesh.name.toUpperCase().includes('PLATE')
      ) {
        return
      }
      const original = mesh.geometry
      const filtered = withoutClipsInSlots(original, moduleBoxes)
      mesh.geometry = filtered
      originals.push({ mesh, geometry: original, filtered })
    })

    return () => {
      originals.forEach(({ mesh, geometry, filtered }) => {
        mesh.geometry = geometry
        filtered.dispose()
      })
    }
  }, [deckModel, moduleSlotIds, deckDefinition])
  // The frame GLB replaces the procedural corner posts. It is a closed housing,
  // so it is drawn as a faint shell. Otherwise its roof hides the deck from above.
  const frameModel = useCadInstance(
    CAD_ASSET_IDS.frame,
    SCENE_COLORS.frame,
    FRAME_MATERIAL_OPTIONS
  )
  useEffect(() => {
    frameModel?.materials.forEach(material => {
      material.transparent = true
      material.opacity = FRAME_SHELL_OPACITY
      material.depthWrite = false
    })
  }, [frameModel])

  const [deckWidth, deckDepth] = deckDefinition.dimensions
  const [cornerX, cornerY] = deckDefinition.cornerOffsetFromOrigin

  const standardSlotIds = deckDefinition.locations.addressableAreas
    .filter(aa => isAddressableAreaStandardSlot(aa.id, deckDefinition))
    .map(aa => aa.id)

  const trashSlotIds = Object.values(invariantContext.trashBinEntities).map(
    trash => trash.location.split('cutout')[1]
  )
  const wasteChuteSlotIds = Object.values(
    invariantContext.wasteChuteEntities
  ).map(chute => chute.location.split('cutout')[1])
  const stagingSlotIds = Object.values(
    invariantContext.stagingAreaEntities
  ).map(area => area.location.split('cutout')[1])

  const postMinCorners: Vec3[] = [
    { x: cornerX - POST_OFFSET_MM, y: cornerY - POST_OFFSET_MM, z: 0 },
    {
      x: cornerX + deckWidth + POST_OFFSET_MM - POST_SIZE_MM,
      y: cornerY - POST_OFFSET_MM,
      z: 0,
    },
    {
      x: cornerX - POST_OFFSET_MM,
      y: cornerY + deckDepth + POST_OFFSET_MM - POST_SIZE_MM,
      z: 0,
    },
    {
      x: cornerX + deckWidth + POST_OFFSET_MM - POST_SIZE_MM,
      y: cornerY + deckDepth + POST_OFFSET_MM - POST_SIZE_MM,
      z: 0,
    },
  ]

  const renderFixture = (
    slotId: string,
    height: number,
    color: string,
    key: string
  ): JSX.Element | null => {
    const box = getSlotBox(slotId, deckDefinition)
    if (box == null) return null
    return (
      <Box3D
        key={key}
        min={box.min}
        size={{ ...box.size, z: height }}
        color={color}
        outlineColor={SCENE_COLORS.slotEdge}
        slotId={slotId}
        onClick={() => {
          onFocusSlot(slotId)
        }}
        onPointerOver={() => {
          onHoverSlot(slotId)
        }}
        onPointerOut={() => {
          onHoverSlot(null)
        }}
      />
    )
  }

  // Trash bins other than the modelled A3 bin keep their procedural fixtures.
  const proceduralTrashSlotIds = trashSlotIds.filter(
    slotId => !hasDeckModel || slotId !== CAD_TRASH_SLOT_ID
  )

  return (
    <group>
      {frameModel != null ? (
        <group rotation={DECK_FRAME_ROTATION}>
          <primitive object={frameModel.object} />
        </group>
      ) : null}

      {deckModel != null ? (
        <group rotation={DECK_FRAME_ROTATION}>
          <primitive object={deckModel.object} />
        </group>
      ) : (
        <Box3D
          min={{ x: cornerX, y: cornerY, z: -4 }}
          size={{ x: deckWidth, y: deckDepth, z: 4 }}
          color={SCENE_COLORS.deck}
          outlineColor={SCENE_COLORS.slotEdge}
        />
      )}

      {standardSlotIds.map(slotId => {
        const box = getSlotBox(slotId, deckDefinition)
        if (box == null) return null
        // With a GLB deck, slot tops are invisible click targets over the model.
        return (
          <Box3D
            key={`slot-${slotId}`}
            min={box.min}
            size={{ ...box.size, z: 1 }}
            color={SCENE_COLORS.slot}
            opacity={hasDeckModel ? 0 : 1}
            outlineColor={hasDeckModel ? undefined : SCENE_COLORS.slotEdge}
            slotId={slotId}
            onClick={() => {
              onFocusSlot(slotId)
            }}
            onPointerOver={() => {
              onHoverSlot(slotId)
            }}
            onPointerOut={() => {
              onHoverSlot(null)
            }}
          />
        )
      })}

      {proceduralTrashSlotIds.map(slotId =>
        renderFixture(
          slotId,
          TRASH_HEIGHT_MM,
          SCENE_COLORS.fixtureDark,
          `trash-${slotId}`
        )
      )}
      {wasteChuteSlotIds.map(slotId =>
        renderFixture(
          slotId,
          WASTE_CHUTE_HEIGHT_MM,
          SCENE_COLORS.fixtureDark,
          `chute-${slotId}`
        )
      )}
      {stagingSlotIds.map(slotId =>
        renderFixture(
          slotId,
          STAGING_LEDGE_MM,
          SCENE_COLORS.fixtureLight,
          `staging-${slotId}`
        )
      )}

      {frameModel == null
        ? postMinCorners.map((corner, index) => (
            <Box3D
              key={`post-${index}`}
              min={corner}
              size={{ x: POST_SIZE_MM, y: POST_SIZE_MM, z: GANTRY_Z_MM + 60 }}
              color={SCENE_COLORS.post}
            />
          ))
        : null}

      <GantryBeam
        tween={tween}
        deckCenterX={cornerX + deckWidth / 2}
        deckCenterY={cornerY + deckDepth / 2}
        deckWidth={deckWidth}
        deckDepth={deckDepth}
      />
    </group>
  )
}

interface GantryBeamProps {
  tween: SceneTweenRef
  deckCenterX: number
  deckCenterY: number
  deckWidth: number
  deckDepth: number
}

const Y_RAIL_WIDTH_MM = 20

/**
 * Gantry X beam riding along fixed horizontal left/right Y-rails at constant
 * height `GANTRY_Z_MM`. Only moves in Y (front-to-back); never shifts in Z.
 */
function GantryBeam(props: GantryBeamProps): JSX.Element {
  const { tween, deckCenterX, deckCenterY, deckWidth, deckDepth } = props
  const groupRef = useRef<Group>(null)

  useFrame(() => {
    const group = groupRef.current
    if (group == null) return
    const { gantryXY } = getStepGantryState(tween.current, performance.now())
    group.position.set(
      ...deckToScene({
        x: deckCenterX,
        y: gantryXY.y + GANTRY_RAIL_Y_OFFSET_MM,
        z: GANTRY_Z_MM,
      })
    )
    group.visible = true
  })

  const [sx, sy, sz] = deckBoxToScene(
    deckWidth,
    GANTRY_DEPTH_MM,
    GANTRY_DEPTH_MM
  )
  const [rx, ry, rz] = deckBoxToScene(
    Y_RAIL_WIDTH_MM,
    deckDepth,
    Y_RAIL_WIDTH_MM
  )
  const leftRailX = deckCenterX - deckWidth / 2 + Y_RAIL_WIDTH_MM / 2
  const rightRailX = deckCenterX + deckWidth / 2 - Y_RAIL_WIDTH_MM / 2

  return (
    <group>
      {/* Stationary horizontal Y-rails so the X-bar's constant Z height is clear. */}
      <mesh
        position={deckToScene({ x: leftRailX, y: deckCenterY, z: GANTRY_Z_MM })}
      >
        <boxGeometry args={[rx, ry, rz]} />
        <meshStandardMaterial
          color={SCENE_COLORS.post}
          roughness={0.48}
          metalness={0.25}
        />
      </mesh>
      <mesh
        position={deckToScene({
          x: rightRailX,
          y: deckCenterY,
          z: GANTRY_Z_MM,
        })}
      >
        <boxGeometry args={[rx, ry, rz]} />
        <meshStandardMaterial
          color={SCENE_COLORS.post}
          roughness={0.48}
          metalness={0.25}
        />
      </mesh>
      <group ref={groupRef}>
        <mesh>
          <boxGeometry args={[sx, sy, sz]} />
          <meshStandardMaterial
            color={SCENE_COLORS.gantry}
            roughness={0.42}
            metalness={0.28}
          />
        </mesh>
        {/* Subtle muted Flex status-bar accent along the front face of the gantry beam. */}
        <mesh position={[0, sy * 0.22, sz / 2 + 0.6]}>
          <boxGeometry args={[sx * 0.42, 4, 1]} />
          <meshStandardMaterial
            color={SCENE_COLORS.gantryAccent}
            roughness={0.35}
            metalness={0.1}
          />
        </mesh>
      </group>
    </group>
  )
}
