/* oxlint-disable react/no-unknown-property -- react-three-fiber scene graph uses three.js intrinsic elements (boxGeometry, meshStandardMaterial, ...) */
import { useEffect, useMemo, useRef } from 'react'
import { useFrame } from '@react-three/fiber'
import { BoxGeometry } from 'three'

import { deckToScene, lerp } from '../geometry/math'
import { SCENE_COLORS } from './sceneStyle'
import { getStepGantryState } from './tween'

import type { BufferGeometry, Group, Mesh } from 'three'
import type { SceneTweenRef } from './tween'

import { CAD_ASSET_IDS, DECK_FRAME_ROTATION } from '../assets/cadAssets'
import { useCadInstance } from '../assets/useCadInstance'

export type { LabwareGripFootprint } from './tween'

/** Procedural fallback proportions matching FLEX GRIPPER DIMENSIONS.PDF (mm). */
const JAW_THICKNESS_MM = 8
const JAW_WIDTH_X_MM = 36
const JAW_HEIGHT_MM = 22
const JAW_CLOSED_GAP_HALF_MM = 30
const JAW_OPEN_GAP_HALF_MM = 46
const JAW_BRIDGE_HEIGHT_MM = 40
const JAW_BRIDGE_DEPTH_Y_MM = 120
const COLUMN_WIDTH_X_MM = 48
const COLUMN_DEPTH_Y_MM = 70
const COLUMN_HEIGHT_MM = 380
const COLUMN_OFFSET_Y_MM = 90

interface GripperViewProps {
  tween: SceneTweenRef
}

function makeJawGeometry(): BufferGeometry {
  const geometry = new BoxGeometry(
    JAW_WIDTH_X_MM,
    JAW_HEIGHT_MM,
    JAW_THICKNESS_MM
  )
  geometry.translate(0, JAW_HEIGHT_MM / 2, 0)
  return geometry
}

/**
 * The Flex gantry gripper. Physically bolted to the right extension mount on
 * the X-carriage, so it is always visible and moves in XY with the gantry rail
 * and pipettes. Uses the calibrated `gripper.glb` CAD model when available,
 * with a Flex-proportioned procedural fallback whose jaws grip along deck Y
 * (the 86 mm front/back sides of SBS labware).
 */
export function GripperView(props: GripperViewProps): JSX.Element {
  const { tween } = props
  const groupRef = useRef<Group>(null)
  const frontJawRef = useRef<Mesh>(null)
  const backJawRef = useRef<Mesh>(null)

  const cadModel = useCadInstance(CAD_ASSET_IDS.gripper, SCENE_COLORS.gripper)
  const jawGeometry = useMemo(makeJawGeometry, [])

  useEffect(() => {
    return () => {
      jawGeometry.dispose()
    }
  }, [jawGeometry])

  useFrame(() => {
    const group = groupRef.current
    if (group == null) return

    const { gripper } = getStepGantryState(tween.current, performance.now())
    group.visible = true
    group.position.set(
      ...deckToScene({ x: gripper.x, y: gripper.y, z: gripper.z })
    )

    if (cadModel == null) {
      const closedHalf = Math.max(
        JAW_CLOSED_GAP_HALF_MM,
        gripper.labwareSizeY / 2 + 1
      )
      const openHalf = Math.max(JAW_OPEN_GAP_HALF_MM, closedHalf + 10)
      const jawOffsetY = lerp(closedHalf, openHalf, gripper.jawOpen)
      if (frontJawRef.current != null) {
        frontJawRef.current.position.set(
          ...deckToScene({ x: 0, y: -jawOffsetY - JAW_THICKNESS_MM / 2, z: 0 })
        )
      }
      if (backJawRef.current != null) {
        backJawRef.current.position.set(
          ...deckToScene({ x: 0, y: jawOffsetY + JAW_THICKNESS_MM / 2, z: 0 })
        )
      }
    }
  })

  return (
    <group ref={groupRef}>
      {cadModel != null ? (
        <group rotation={DECK_FRAME_ROTATION}>
          <primitive object={cadModel.object} />
        </group>
      ) : (
        <>
          <mesh ref={frontJawRef} geometry={jawGeometry}>
            <meshStandardMaterial
              color={SCENE_COLORS.gripperJaw}
              roughness={0.7}
            />
          </mesh>
          <mesh ref={backJawRef} geometry={jawGeometry}>
            <meshStandardMaterial
              color={SCENE_COLORS.gripperJaw}
              roughness={0.7}
            />
          </mesh>
          <mesh
            position={deckToScene({
              x: 0,
              y: 10,
              z: JAW_HEIGHT_MM + JAW_BRIDGE_HEIGHT_MM / 2,
            })}
          >
            <boxGeometry
              args={[
                JAW_WIDTH_X_MM,
                JAW_BRIDGE_HEIGHT_MM,
                JAW_BRIDGE_DEPTH_Y_MM,
              ]}
            />
            <meshStandardMaterial color={SCENE_COLORS.gripper} />
          </mesh>
          <mesh
            position={deckToScene({
              x: 0,
              y: COLUMN_OFFSET_Y_MM,
              z: JAW_HEIGHT_MM + COLUMN_HEIGHT_MM / 2,
            })}
          >
            <boxGeometry
              args={[COLUMN_WIDTH_X_MM, COLUMN_HEIGHT_MM, COLUMN_DEPTH_Y_MM]}
            />
            <meshStandardMaterial color={SCENE_COLORS.gripper} />
          </mesh>
        </>
      )}
    </group>
  )
}
