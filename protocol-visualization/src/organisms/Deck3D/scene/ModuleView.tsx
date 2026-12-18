/* oxlint-disable react/no-unknown-property -- react-three-fiber scene graph uses three.js intrinsic elements (boxGeometry, meshStandardMaterial, ...) */
import { useEffect, useMemo, useRef } from 'react'
import { useFrame } from '@react-three/fiber'
import { Color } from 'three'

import {
  ABSORBANCE_READER_TYPE,
  FLEX_STACKER_MODULE_TYPE,
  HEATERSHAKER_MODULE_TYPE,
  MAGNETIC_MODULE_TYPE,
  TEMPERATURE_MODULE_TYPE,
  THERMOCYCLER_MODULE_TYPE,
  getModuleDef,
} from '@opentrons/shared-data'

import { deckToScene, getShakeOffsetMm, lerp } from '../geometry/math'
import { getStackerFrame } from '../geometry/motion'
import {
  STACKER_HOPPER_OFFSET_X_MM,
  getModuleFrontLeftBottom,
  getModuleTopHeightMm,
} from '../geometry/placement'
import { Box3D } from './Box3D'
import { SCENE_COLORS, STACKER_BODY_HEIGHT_MM } from './sceneStyle'
import { getTweenLinearProgress, getTweenProgress } from './tween'

import type { Group, Mesh, MeshStandardMaterial } from 'three'
import type {
  DeckDefinition,
  ModuleDefinition,
  ModuleModel,
  ModuleType,
} from '@opentrons/shared-data'
import type { CadAssetId, CadMaterialOptions } from '../assets/cadAssets'
import type { Vec3 } from '../geometry/types'
import type { SceneTweenRef } from './tween'

import { CAD_ASSET_IDS, DECK_FRAME_ROTATION } from '../assets/cadAssets'
import { useCadInstance } from '../assets/useCadInstance'

const THERMOCYCLER_LID_MM = 16
const ABSORBANCE_LID_MM = 10
const LID_OPEN_ANGLE_RAD = (100 * Math.PI) / 180
const LATCH_TRAVEL_MM = 12
/** Translucent shell opacity for the Flex Stacker tower so stored labware inside is clearly visible. */
const STACKER_SHELL_OPACITY = 0.18

const MODULE_MATERIAL_OPTIONS: Partial<Record<ModuleType, CadMaterialOptions>> =
  {
    [HEATERSHAKER_MODULE_TYPE]: {
      preset: 'aluminum',
      resolveNodeStyle: mesh =>
        mesh.name === 'solid-02' || mesh.name === 'solid-03'
          ? { color: SCENE_COLORS.moduleHeaterShakerTop, preset: 'matte' }
          : null,
    },
    [TEMPERATURE_MODULE_TYPE]: {
      preset: 'aluminum',
    },
    [MAGNETIC_MODULE_TYPE]: {
      preset: 'aluminum',
      resolveNodeStyle: mesh => {
        if (mesh.name === 'solid-01') return null
        if (mesh.name === 'solid-02') {
          return { color: SCENE_COLORS.moduleMagneticCollar, preset: 'matte' }
        }
        return { color: SCENE_COLORS.moduleMagneticPost, preset: 'nickel' }
      },
    },
    [FLEX_STACKER_MODULE_TYPE]: {
      preset: 'aluminum',
      resolveNodeStyle: mesh =>
        mesh.name === 'solid-07'
          ? { color: SCENE_COLORS.moduleStackerShuttle, preset: 'matte' }
          : null,
    },
  }

function getBodyColor(moduleType: ModuleType): string {
  switch (moduleType) {
    case THERMOCYCLER_MODULE_TYPE:
      return SCENE_COLORS.moduleThermocycler
    case HEATERSHAKER_MODULE_TYPE:
      return SCENE_COLORS.moduleHeaterShaker
    case TEMPERATURE_MODULE_TYPE:
      return SCENE_COLORS.moduleTemperature
    case MAGNETIC_MODULE_TYPE:
      return SCENE_COLORS.moduleMagnetic
    case ABSORBANCE_READER_TYPE:
      return SCENE_COLORS.moduleAbsorbance
    case FLEX_STACKER_MODULE_TYPE:
      return SCENE_COLORS.moduleStacker
    default:
      return SCENE_COLORS.moduleHeaterShaker
  }
}

/**
 * CAD body for a module type, when one has been converted. The thermocycler
 * stays procedural: its GLB has the lid closed, and the lid animates.
 */
function getModuleCadAssetId(moduleType: ModuleType): CadAssetId | null {
  switch (moduleType) {
    case HEATERSHAKER_MODULE_TYPE:
      return CAD_ASSET_IDS.heaterShaker
    case TEMPERATURE_MODULE_TYPE:
      return CAD_ASSET_IDS.temperatureModule
    case MAGNETIC_MODULE_TYPE:
      return CAD_ASSET_IDS.magneticModule
    case FLEX_STACKER_MODULE_TYPE:
      return CAD_ASSET_IDS.flexStacker
    default:
      return null
  }
}

interface ModuleViewProps {
  moduleId: string
  moduleType: ModuleType
  model: ModuleModel
  deckDefinition: DeckDefinition
  tween: SceneTweenRef
  onFocusSlot: (slotId: string) => void
}

/**
 * A module drawn to scale from its shared-data definition. Lids, latches,
 * shaking, and heat or magnet state animate from the pose in `tween`.
 */
export function ModuleView(props: ModuleViewProps): JSX.Element {
  const { moduleId, moduleType, model, deckDefinition, tween, onFocusSlot } =
    props
  const definition: ModuleDefinition = useMemo(
    () => getModuleDef(model),
    [model]
  )
  const { xDimension, yDimension } = definition.dimensions
  const bodyHeight =
    moduleType === FLEX_STACKER_MODULE_TYPE
      ? STACKER_BODY_HEIGHT_MM
      : getModuleTopHeightMm(definition)

  const hasLid =
    moduleType === THERMOCYCLER_MODULE_TYPE ||
    moduleType === ABSORBANCE_READER_TYPE
  const lidThickness =
    moduleType === THERMOCYCLER_MODULE_TYPE
      ? THERMOCYCLER_LID_MM
      : ABSORBANCE_LID_MM

  const cadModel = useCadInstance(
    getModuleCadAssetId(moduleType),
    getBodyColor(moduleType),
    MODULE_MATERIAL_OPTIONS[moduleType]
  )
  // Locate the moving shuttle node (`solid-07`) inside flex-stacker.glb so we
  // can slide it along local +X into the external hopper during retrieve/store.
  const stackerShuttle = useMemo(() => {
    if (moduleType !== FLEX_STACKER_MODULE_TYPE || cadModel == null) return null
    let found: { node: Mesh; baseX: number } | null = null
    cadModel.object.traverse(child => {
      const mesh = child as Mesh
      if (mesh.isMesh && mesh.name === 'solid-07') {
        found = { node: mesh, baseX: mesh.position.x }
      }
    })
    return found as { node: Mesh; baseX: number } | null
  }, [moduleType, cadModel])

  // Make the Flex Stacker's outer tower translucent (like the Flex enclosure)
  // so labware stacked inside the hopper is highly visible, while keeping the
  // moving shuttle (`solid-07`) solid.
  useEffect(() => {
    if (moduleType !== FLEX_STACKER_MODULE_TYPE || cadModel == null) return
    cadModel.object.traverse(child => {
      const mesh = child as Mesh
      if (!mesh.isMesh || mesh.name === 'solid-07') return
      const mat = mesh.material as MeshStandardMaterial | undefined
      if (mat != null) {
        mat.transparent = true
        mat.opacity = STACKER_SHELL_OPACITY
        mat.depthWrite = false
      }
    })
  }, [moduleType, cadModel])
  const groupRef = useRef<Group>(null)
  const bodyRef = useRef<Mesh>(null)
  const lidPivotRef = useRef<Group>(null)
  const latchRef = useRef<Group>(null)
  const flbCache = useRef<{ slotId: string | null; flb: Vec3 | null }>({
    slotId: null,
    flb: null,
  })
  const colors = useMemo(
    () => ({
      base: new Color(getBodyColor(moduleType)),
      heat: new Color(SCENE_COLORS.heatTint),
      magnet: new Color(SCENE_COLORS.magnetTint),
    }),
    [moduleType]
  )

  useFrame(() => {
    const group = groupRef.current
    if (group == null) return
    const { prev, next } = tween.current
    const now = performance.now()
    const t = getTweenProgress(tween.current, now)
    const nextModule = next.modules[moduleId]
    const prevModule = prev.modules[moduleId]

    if (nextModule == null) {
      group.visible = false
      return
    }
    group.visible = true

    if (flbCache.current.slotId !== nextModule.slotId) {
      flbCache.current = {
        slotId: nextModule.slotId,
        flb: getModuleFrontLeftBottom(
          nextModule.slotId,
          definition,
          deckDefinition
        ),
      }
    }
    const flb = flbCache.current.flb
    if (flb == null) {
      group.visible = false
      return
    }

    group.userData.slotId = nextModule.slotId
    const shake = getShakeOffsetMm(nextModule.shakeRpm, now)
    group.position.set(...deckToScene({ x: flb.x + shake, y: flb.y, z: flb.z }))

    const lidOpen = lerp(prevModule?.lidOpen ?? 0, nextModule.lidOpen, t)
    if (lidPivotRef.current != null) {
      lidPivotRef.current.rotation.x = -lidOpen * LID_OPEN_ANGLE_RAD
    }

    const latchOpen = lerp(prevModule?.latchOpen ?? 0, nextModule.latchOpen, t)
    if (latchRef.current != null) {
      latchRef.current.position.set(
        ...deckToScene({ x: 0, y: -LATCH_TRAVEL_MM * latchOpen, z: 0 })
      )
    }

    if (stackerShuttle != null) {
      const activeOp = next.activeOp
      if (activeOp.kind === 'stacker' && activeOp.moduleId === moduleId) {
        const frame = getStackerFrame(
          activeOp.action,
          getTweenLinearProgress(tween.current, now)
        )
        stackerShuttle.node.position.x =
          stackerShuttle.baseX +
          frame.shuttleRetract * STACKER_HOPPER_OFFSET_X_MM
      } else {
        stackerShuttle.node.position.x = stackerShuttle.baseX
      }
    }

    const heated = lerp(prevModule?.heated ?? 0, nextModule.heated, t)
    const magnet = lerp(
      prevModule?.magnetEngaged ?? 0,
      nextModule.magnetEngaged,
      t
    )
    const material = bodyRef.current?.material as
      | MeshStandardMaterial
      | undefined
    if (cadModel != null) {
      cadModel.materials.forEach((target, index) => {
        const base = cadModel.baseColors[index] ?? colors.base
        target.color
          .copy(base)
          .lerp(colors.heat, heated * 0.55)
          .lerp(colors.magnet, magnet * 0.5)
      })
    } else if (material != null) {
      material.color
        .copy(colors.base)
        .lerp(colors.heat, heated * 0.55)
        .lerp(colors.magnet, magnet * 0.5)
    }
  })

  return (
    <group ref={groupRef}>
      {/* With a CAD model this box is invisible and only handles focus clicks. */}
      <Box3D
        ref={bodyRef}
        min={{ x: 0, y: 0, z: 0 }}
        size={{ x: xDimension, y: yDimension, z: bodyHeight }}
        color={getBodyColor(moduleType)}
        opacity={cadModel != null ? 0 : 1}
        outlineColor={cadModel != null ? undefined : SCENE_COLORS.slotEdge}
        onClick={() => {
          const slotId = tween.current.next.modules[moduleId]?.slotId
          if (slotId != null) onFocusSlot(slotId)
        }}
      />

      {cadModel != null ? (
        // The CAD origin is the footprint centre at the base plane.
        <group
          position={deckToScene({
            x: xDimension / 2,
            y: yDimension / 2,
            z: 0,
          })}
        >
          <group rotation={DECK_FRAME_ROTATION}>
            <primitive object={cadModel.object} />
          </group>
        </group>
      ) : null}

      {hasLid && cadModel == null ? (
        <group
          ref={lidPivotRef}
          position={deckToScene({
            x: xDimension / 2,
            y: yDimension,
            z: bodyHeight,
          })}
        >
          <Box3D
            min={{ x: -xDimension / 2, y: -yDimension, z: 0 }}
            size={{ x: xDimension, y: yDimension, z: lidThickness }}
            color={
              moduleType === THERMOCYCLER_MODULE_TYPE
                ? SCENE_COLORS.moduleThermocyclerLid
                : SCENE_COLORS.moduleAbsorbanceLid
            }
            outlineColor={SCENE_COLORS.slotEdge}
          />
          {moduleType === THERMOCYCLER_MODULE_TYPE ? (
            <Box3D
              min={{
                x: -xDimension * 0.34,
                y: -yDimension * 0.82,
                z: -1,
              }}
              size={{
                x: xDimension * 0.68,
                y: yDimension * 0.64,
                z: 1.5,
              }}
              color={SCENE_COLORS.moduleThermocyclerPad}
            />
          ) : null}
        </group>
      ) : null}

      {moduleType === HEATERSHAKER_MODULE_TYPE && cadModel == null ? (
        <group
          ref={latchRef}
          position={deckToScene({
            x: xDimension - 14,
            y: 0,
            z: bodyHeight,
          })}
        >
          <Box3D
            min={{ x: 0, y: 0, z: 0 }}
            size={{ x: 10, y: 6, z: 8 }}
            color={SCENE_COLORS.moduleAbsorbance}
          />
        </group>
      ) : null}
    </group>
  )
}
