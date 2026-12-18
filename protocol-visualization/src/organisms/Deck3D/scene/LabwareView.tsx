/* oxlint-disable react/no-unknown-property -- react-three-fiber scene graph uses three.js intrinsic elements (boxGeometry, meshStandardMaterial, ...) */
import { useEffect, useMemo, useRef } from 'react'
import { useFrame } from '@react-three/fiber'
import { BoxGeometry, CylinderGeometry, DoubleSide } from 'three'

import { deckToScene, getShakeOffsetMm, lerp } from '../geometry/math'
import { getGripperFrame, getStackerFrame } from '../geometry/motion'
import {
  getLabwareDimensionsMm,
  getLabwareFrontLeftBottomOffset,
} from '../geometry/placement'
import { getWellLiquidHeightMm } from '../geometry/wellLiquid'
import { Box3D } from './Box3D'
import { LABWARE_LIFT_MM, SCENE_COLORS, TIP_LENGTH_MM } from './sceneStyle'
import {
  getActionProgress,
  getTweenLinearProgress,
  getTweenProgress,
} from './tween'

import type { BufferGeometry, Group, Mesh, MeshStandardMaterial } from 'three'
import type { LabwareDefinition2 } from '@opentrons/shared-data'
import type { Vec3 } from '../geometry/types'
import type { SceneTweenRef } from './tween'

/** Pointer target inside the 3D scene. Reported to the view for tooltips. */
export interface SceneHover {
  labwareId: string
  /** The well under the pointer, when it is over a well. */
  wellName: string | null
  /** Pointer position in client pixels. */
  clientX: number
  clientY: number
}

/** How strongly a liquid column wobbles while mixing, as a fraction of its height. */
const MIX_WOBBLE_FRACTION = 0.12
/** Mix wobble frequency in Hz. */
const MIX_WOBBLE_HZ = 2

interface WellGeometry {
  name: string
  x: number
  y: number
  z: number
  depth: number
  shape: 'circular' | 'rectangular'
  diameter: number
  xDimension: number
  yDimension: number
}

function getWellGeometries(definition: LabwareDefinition2): WellGeometry[] {
  return Object.entries(definition.wells).map(([name, well]) => ({
    name,
    x: well.x,
    y: well.y,
    z: well.z,
    depth: well.depth,
    shape: well.shape,
    diameter: well.shape === 'circular' ? well.diameter : 0,
    xDimension: well.shape === 'rectangular' ? well.xDimension : 0,
    yDimension: well.shape === 'rectangular' ? well.yDimension : 0,
  }))
}

function makeLiquidGeometry(well: WellGeometry): BufferGeometry {
  // Unit height, base at y = 0, so scale.y maps directly to millimeters.
  const geometry =
    well.shape === 'circular'
      ? new CylinderGeometry(well.diameter / 2, well.diameter / 2, 1, 24)
      : new BoxGeometry(well.xDimension, 1, well.yDimension)
  geometry.translate(0, 0.5, 0)
  return geometry
}

interface LabwareViewProps {
  labwareId: string
  definition: LabwareDefinition2
  tween: SceneTweenRef
  onFocusSlot: (slotId: string) => void
  onHover: (hover: SceneHover | null) => void
}

/**
 * A labware drawn in deck coordinates. Its origin follows the pose from
 * `tween`. A labware held by the gripper moves on the gripper schedule. Liquid
 * column heights and tip presence update every frame.
 */
export function LabwareView(props: LabwareViewProps): JSX.Element {
  const { labwareId, definition, tween, onFocusSlot, onHover } = props
  const groupRef = useRef<Group>(null)
  const liquidRefs = useRef<Record<string, Mesh | null>>({})
  const tipRefs = useRef<Record<string, Mesh | null>>({})

  const dims = useMemo(() => getLabwareDimensionsMm(definition), [definition])
  const flbOffset = useMemo(
    () => getLabwareFrontLeftBottomOffset(definition),
    [definition]
  )
  const wells = useMemo(() => getWellGeometries(definition), [definition])
  const isTiprack = definition.parameters.isTiprack

  const liquidGeometries = useMemo(
    () =>
      new Map<string, BufferGeometry>(
        wells.map(well => [well.name, makeLiquidGeometry(well)])
      ),
    [wells]
  )

  const tipGeometry = useMemo(() => {
    const geometry = new CylinderGeometry(3.4, 1.2, TIP_LENGTH_MM, 12)
    geometry.translate(0, TIP_LENGTH_MM / 2, 0)
    return geometry
  }, [])

  useEffect(() => {
    return () => {
      liquidGeometries.forEach(geometry => {
        geometry.dispose()
      })
      tipGeometry.dispose()
    }
  }, [liquidGeometries, tipGeometry])

  useFrame(() => {
    const group = groupRef.current
    if (group == null) return
    const { prev, next } = tween.current
    const now = performance.now()
    const t = getTweenProgress(tween.current, now)
    const actionT = getActionProgress(tween.current, now)
    const linear = getTweenLinearProgress(tween.current, now)
    const nextLabware = next.labware[labwareId]
    const prevLabware = prev.labware[labwareId]

    if (nextLabware == null) {
      group.visible = false
      return
    }
    group.visible = true
    group.userData.slotId = nextLabware.slotId

    const startOrigin: Vec3 = prevLabware?.origin ?? nextLabware.origin
    const moving = next.gripperLabwareId === labwareId
    const shakeRpm =
      nextLabware.moduleId != null
        ? (next.modules[nextLabware.moduleId]?.shakeRpm ?? 0)
        : 0
    const shake = getShakeOffsetMm(shakeRpm, now)

    let origin: Vec3
    if (moving) {
      // The gripper schedule carries the labware from source to destination.
      const frame = getGripperFrame(linear)
      origin = {
        x: lerp(startOrigin.x, nextLabware.origin.x, frame.carry),
        y: lerp(startOrigin.y, nextLabware.origin.y, frame.carry),
        z:
          lerp(startOrigin.z, nextLabware.origin.z, frame.carry) +
          frame.lift * LABWARE_LIFT_MM,
      }
    } else if (
      next.activeOp.kind === 'stacker' &&
      (nextLabware.moduleId === next.activeOp.moduleId ||
        prevLabware?.moduleId === next.activeOp.moduleId)
    ) {
      // Flex Stacker retrieve/store: transferred labware moves vertically in
      // the hopper and horizontally with the shuttle; remaining hopper items
      // shift vertically during the elevator phase.
      const stackerFrame = getStackerFrame(next.activeOp.action, linear)
      const isTransferred = Math.abs(nextLabware.origin.x - startOrigin.x) > 50
      if (isTransferred) {
        origin = {
          x: lerp(startOrigin.x, nextLabware.origin.x, stackerFrame.transferXY),
          y: lerp(startOrigin.y, nextLabware.origin.y, stackerFrame.transferXY),
          z: lerp(startOrigin.z, nextLabware.origin.z, stackerFrame.transferZ),
        }
      } else {
        origin = {
          x: lerp(startOrigin.x, nextLabware.origin.x, t),
          y: lerp(startOrigin.y, nextLabware.origin.y, t),
          z: lerp(
            startOrigin.z,
            nextLabware.origin.z,
            stackerFrame.elevatorProgress
          ),
        }
      }
    } else {
      origin = {
        x: lerp(startOrigin.x, nextLabware.origin.x, t) + shake,
        y: lerp(startOrigin.y, nextLabware.origin.y, t),
        z: lerp(startOrigin.z, nextLabware.origin.z, t),
      }
    }
    group.position.set(...deckToScene(origin))

    const activeOp = next.activeOp
    wells.forEach(well => {
      const mesh = liquidRefs.current[well.name]
      if (mesh == null) return
      const volume = lerp(
        prevLabware?.wells[well.name]?.volumeUl ?? 0,
        nextLabware.wells[well.name]?.volumeUl ?? 0,
        actionT
      )
      const isMixedWell =
        actionT > 0 &&
        activeOp.kind === 'liquid' &&
        activeOp.action === 'mix' &&
        activeOp.labwareId === labwareId &&
        activeOp.wellName === well.name
      const wobble = isMixedWell
        ? 1 +
          MIX_WOBBLE_FRACTION *
            Math.sin((now / 1000) * 2 * Math.PI * MIX_WOBBLE_HZ)
        : 1
      const height =
        getWellLiquidHeightMm(volume, definition, well.name) * wobble
      mesh.visible = height > 0.01
      mesh.scale.set(1, height, 1)
      const color =
        nextLabware.wells[well.name]?.color ??
        prevLabware?.wells[well.name]?.color ??
        SCENE_COLORS.liquidDefault
      ;(mesh.material as MeshStandardMaterial).color.set(color)
    })

    if (isTiprack) {
      wells.forEach(well => {
        const mesh = tipRefs.current[well.name]
        if (mesh == null) return
        const present =
          actionT >= 0.5
            ? nextLabware.tipPresent?.[well.name]
            : prevLabware?.tipPresent?.[well.name]
        mesh.visible = present === true
      })
    }
  })

  return (
    <group
      ref={groupRef}
      onClick={event => {
        event.stopPropagation()
        const slotId = tween.current.next.labware[labwareId]?.slotId
        if (slotId != null) onFocusSlot(slotId)
      }}
      onPointerOver={event => {
        event.stopPropagation()
        onHover({
          labwareId,
          wellName: null,
          clientX: event.nativeEvent.clientX,
          clientY: event.nativeEvent.clientY,
        })
      }}
      onPointerOut={() => {
        onHover(null)
      }}
    >
      <Box3D
        min={flbOffset}
        size={dims}
        color={SCENE_COLORS.labwarePlate}
        opacity={0.92}
        outlineColor={SCENE_COLORS.labwareEdge}
      />

      {wells.map(well => {
        const bottom = { x: well.x, y: well.y, z: well.z }
        const liquidGeometry = liquidGeometries.get(well.name)
        return (
          <group key={well.name}>
            {well.shape === 'circular' ? (
              <mesh
                position={deckToScene({
                  x: well.x,
                  y: well.y,
                  z: well.z + well.depth / 2,
                })}
                onPointerOver={event => {
                  event.stopPropagation()
                  onHover({
                    labwareId,
                    wellName: well.name,
                    clientX: event.nativeEvent.clientX,
                    clientY: event.nativeEvent.clientY,
                  })
                }}
              >
                <cylinderGeometry
                  args={[
                    well.diameter / 2,
                    well.diameter / 2,
                    well.depth,
                    20,
                    1,
                    true,
                  ]}
                />
                <meshStandardMaterial
                  color={SCENE_COLORS.well}
                  side={DoubleSide}
                  roughness={0.9}
                />
              </mesh>
            ) : (
              <Box3D
                min={{
                  x: well.x - well.xDimension / 2,
                  y: well.y - well.yDimension / 2,
                  z: well.z,
                }}
                size={{
                  x: well.xDimension,
                  y: well.yDimension,
                  z: well.depth,
                }}
                color={SCENE_COLORS.well}
                opacity={0.25}
                outlineColor={SCENE_COLORS.well}
              />
            )}

            {liquidGeometry != null ? (
              <mesh
                ref={element => {
                  liquidRefs.current[well.name] = element
                }}
                geometry={liquidGeometry}
                position={deckToScene(bottom)}
                visible={false}
              >
                <meshStandardMaterial
                  color={SCENE_COLORS.liquidDefault}
                  transparent
                  opacity={0.85}
                  roughness={0.4}
                />
              </mesh>
            ) : null}

            {isTiprack ? (
              <mesh
                ref={element => {
                  tipRefs.current[well.name] = element
                }}
                geometry={tipGeometry}
                position={deckToScene(bottom)}
                visible={false}
              >
                <meshStandardMaterial
                  color={SCENE_COLORS.tip}
                  roughness={0.5}
                />
              </mesh>
            ) : null}
          </group>
        )
      })}
    </group>
  )
}
