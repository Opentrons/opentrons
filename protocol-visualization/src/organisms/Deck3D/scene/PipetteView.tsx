/* oxlint-disable react/no-unknown-property -- react-three-fiber scene graph uses three.js intrinsic elements (boxGeometry, meshStandardMaterial, ...) */
import { useEffect, useMemo, useRef } from 'react'
import { useFrame } from '@react-three/fiber'
import { BoxGeometry, CylinderGeometry, Matrix4 } from 'three'

import { getMountXYOffset } from '../geometry/gantry'
import { deckToScene, lerp } from '../geometry/math'
import {
  getActiveNozzleOffsets,
  getHeadCenterOffsetFromPrimary,
} from '../geometry/nozzles'
import {
  GANTRY_Z_MM,
  PARKED_PIPETTE_Z_MM,
  SCENE_COLORS,
  TIP_LENGTH_MM,
} from './sceneStyle'
import {
  getActionProgress,
  getStepGantryState,
  getTweenProgress,
} from './tween'

import type {
  BufferGeometry,
  Group,
  InstancedMesh,
  Mesh,
  MeshStandardMaterial,
} from 'three'
import type { CadAssetId, CadMaterialOptions } from '../assets/cadAssets'
import type { SceneTweenRef } from './tween'

import { CAD_ASSET_IDS, DECK_FRAME_ROTATION } from '../assets/cadAssets'
import { useCadInstance } from '../assets/useCadInstance'

/** Visible nozzle height when no tip is attached, in mm. Approximate. */
const NOZZLE_LENGTH_MM = 8
/** Outer tip radii (frustum), in mm. */
const TIP_OUTER_BOTTOM_RADIUS_MM = 1.2
const TIP_OUTER_TOP_RADIUS_MM = 3.4
/** Inner liquid frustum radii, inset inside the tip wall so liquid never pokes out. */
const TIP_WALL_THICKNESS_MM = 0.25
const TIP_LIQUID_BOTTOM_Z_MM = 0.5
const TIP_LIQUID_TOP_MARGIN_MM = 4
const TIP_MAX_LIQUID_HEIGHT_MM =
  TIP_LENGTH_MM - TIP_LIQUID_BOTTOM_Z_MM - TIP_LIQUID_TOP_MARGIN_MM
const TIP_INNER_BOTTOM_RADIUS_MM =
  TIP_OUTER_BOTTOM_RADIUS_MM - TIP_WALL_THICKNESS_MM
const TIP_INNER_TOP_RADIUS_MM = TIP_OUTER_TOP_RADIUS_MM - TIP_WALL_THICKNESS_MM
const TIP_INNER_SLOPE =
  (TIP_INNER_TOP_RADIUS_MM - TIP_INNER_BOTTOM_RADIUS_MM) /
  TIP_MAX_LIQUID_HEIGHT_MM

/**
 * Exact height (in mm) of a liquid volume (in uL = mm^3) inside the tapered
 * conical frustum of a pipette tip:
 *   V(h) = (pi / 3k) * ((r0 + k*h)^3 - r0^3)
 */
export function tipLiquidHeightMm(volumeUl: number): number {
  if (volumeUl <= 0) return 0
  const r0 = TIP_INNER_BOTTOM_RADIUS_MM
  const k = TIP_INNER_SLOPE
  const rTopCubed = r0 * r0 * r0 + (3 * k * volumeUl) / Math.PI
  const h = (Math.cbrt(rTopCubed) - r0) / k
  return Math.min(TIP_MAX_LIQUID_HEIGHT_MM, Math.max(0, h))
}

interface TipLiquidFrustum {
  geometry: BufferGeometry
  /** Unit radial (x, z) and top/bottom flag for each vertex, for allocation-free height updates. */
  unitX: Float32Array
  unitZ: Float32Array
  isTop: Uint8Array
}

function makeTipLiquidFrustum(): TipLiquidFrustum {
  const geometry = new CylinderGeometry(1, 1, 1, 12)
  const pos = geometry.getAttribute('position')
  const count = pos.count
  const unitX = new Float32Array(count)
  const unitZ = new Float32Array(count)
  const isTop = new Uint8Array(count)
  for (let i = 0; i < count; i++) {
    unitX[i] = pos.getX(i)
    unitZ[i] = pos.getZ(i)
    isTop[i] = pos.getY(i) > 0 ? 1 : 0
  }
  return { geometry, unitX, unitZ, isTop }
}

/** Updates the frustum vertices in-place to match height `h` along the tip's inner taper. */
function updateTipLiquidFrustum(
  frustum: TipLiquidFrustum,
  heightMm: number
): void {
  const pos = frustum.geometry.getAttribute('position')
  const rBot = TIP_INNER_BOTTOM_RADIUS_MM
  const rTop = rBot + TIP_INNER_SLOPE * heightMm
  const yBot = TIP_LIQUID_BOTTOM_Z_MM
  const yTop = yBot + heightMm
  for (let i = 0; i < pos.count; i++) {
    if (frustum.isTop[i] === 1) {
      pos.setXYZ(i, frustum.unitX[i] * rTop, yTop, frustum.unitZ[i] * rTop)
    } else {
      pos.setXYZ(i, frustum.unitX[i] * rBot, yBot, frustum.unitZ[i] * rBot)
    }
  }
  pos.needsUpdate = true
}

interface PipetteViewProps {
  pipetteId: string
  channels: number
  tween: SceneTweenRef
}

/** Head footprint by channel count, in deck mm. Approximate. */
function makeBodyGeometry(channels: number): BufferGeometry {
  const geometry =
    channels === 1
      ? new CylinderGeometry(14, 14, 1, 24)
      : channels <= 8
        ? new BoxGeometry(25, 1, 63)
        : new BoxGeometry(120, 1, 80)
  geometry.translate(0, 0.5, 0)
  return geometry
}

const PIPETTE_MATERIAL_OPTIONS: CadMaterialOptions = {
  preset: 'aluminum',
  resolveNodeStyle: mesh => {
    const upper = mesh.name.toUpperCase()
    if (
      upper.includes('SCREW') ||
      upper.includes('STICKER') ||
      upper.includes('EJECTOR')
    ) {
      return { color: SCENE_COLORS.pipetteFaceplate, preset: 'matte' }
    }
    return null
  },
}

/** CAD head for a channel count, when one has been converted. */
function getCadAssetId(channels: number): CadAssetId | null {
  if (channels === 1) return CAD_ASSET_IDS.pipetteSingleChannel
  if (channels === 8) return CAD_ASSET_IDS.pipetteEightChannel
  if (channels === 96) return CAD_ASSET_IDS.pipetteNinetySixChannel
  return null
}

/**
 * A pipette head. The origin is the critical point (primary nozzle / tip end).
 * Multi-channel pipettes render translucent tips and conical liquid volumes
 * inside every active nozzle per the current nozzle configuration. Liquid
 * volume and tip attachment animate only during the in-place action phase
 * after the pipette's arc travel finishes.
 */
export function PipetteView(props: PipetteViewProps): JSX.Element {
  const { pipetteId, channels, tween } = props
  const maxInstances = Math.max(1, channels)
  const groupRef = useRef<Group>(null)
  const cadSeatRef = useRef<Group>(null)
  const bodyRef = useRef<Mesh>(null)
  const tipMeshRef = useRef<InstancedMesh>(null)
  const liquidMeshRef = useRef<InstancedMesh>(null)
  const lastLiquidHeightRef = useRef<number>(-1)
  const cadModel = useCadInstance(
    getCadAssetId(channels),
    SCENE_COLORS.pipetteBody,
    PIPETTE_MATERIAL_OPTIONS
  )

  const bodyGeometry = useMemo(() => makeBodyGeometry(channels), [channels])
  const tipGeometry = useMemo(() => {
    const geometry = new CylinderGeometry(
      TIP_OUTER_TOP_RADIUS_MM,
      TIP_OUTER_BOTTOM_RADIUS_MM,
      TIP_LENGTH_MM,
      12
    )
    geometry.translate(0, TIP_LENGTH_MM / 2, 0)
    return geometry
  }, [])
  const liquidFrustum = useMemo(makeTipLiquidFrustum, [])
  const nozzleGeometry = useMemo(() => {
    const geometry = new CylinderGeometry(2.5, 2.5, NOZZLE_LENGTH_MM, 12)
    geometry.translate(0, NOZZLE_LENGTH_MM / 2, 0)
    return geometry
  }, [])
  const instanceMatrix = useMemo(() => new Matrix4(), [])

  useEffect(() => {
    return () => {
      bodyGeometry.dispose()
      tipGeometry.dispose()
      liquidFrustum.geometry.dispose()
      nozzleGeometry.dispose()
    }
  }, [bodyGeometry, tipGeometry, liquidFrustum, nozzleGeometry])

  useFrame(() => {
    const group = groupRef.current
    if (group == null) return
    const current = tween.current
    const { prev, next } = current
    const now = performance.now()
    const t = getTweenProgress(current, now)
    const actionT = getActionProgress(current, now)
    const nextPipette = next.pipettes[pipetteId]
    const prevPipette = prev.pipettes[pipetteId]
    if (nextPipette == null) {
      group.visible = false
      return
    }
    group.visible = true

    const gantryState = getStepGantryState(current, now)
    const mountOffset = getMountXYOffset(nextPipette.mount)
    const isActive =
      gantryState.activePipetteId === pipetteId &&
      gantryState.activePipettePosition != null
    const prevZ =
      (prev.activePipetteId === pipetteId
        ? prevPipette?.position?.z
        : undefined) ?? PARKED_PIPETTE_Z_MM
    const z = isActive
      ? gantryState.activePipettePosition!.z
      : lerp(prevZ, PARKED_PIPETTE_Z_MM, t)
    const position = {
      x: gantryState.gantryXY.x + mountOffset.x,
      y: gantryState.gantryXY.y + mountOffset.y,
      z,
    }
    group.position.set(...deckToScene(position))

    const hasTip =
      actionT >= 0.5 ? nextPipette.hasTip : prevPipette?.hasTip === true
    const bodyBase = hasTip ? TIP_LENGTH_MM : NOZZLE_LENGTH_MM
    const headCenter = getHeadCenterOffsetFromPrimary(
      channels,
      nextPipette.nozzles,
      nextPipette.primaryNozzle
    )
    if (cadSeatRef.current != null) {
      cadSeatRef.current.position.set(
        ...deckToScene({
          x: headCenter.x,
          y: headCenter.y,
          z: hasTip ? TIP_LENGTH_MM : 0,
        })
      )
    }
    if (bodyRef.current != null) {
      bodyRef.current.position.set(
        ...deckToScene({ x: headCenter.x, y: headCenter.y, z: bodyBase })
      )
      bodyRef.current.scale.y = Math.max(1, GANTRY_Z_MM - position.z - bodyBase)
    }

    const activeNozzles = hasTip
      ? getActiveNozzleOffsets(
          channels,
          nextPipette.nozzles,
          nextPipette.primaryNozzle
        )
      : []

    const tipMesh = tipMeshRef.current
    if (tipMesh != null) {
      tipMesh.visible = hasTip && activeNozzles.length > 0
      tipMesh.count = activeNozzles.length
      for (let i = 0; i < activeNozzles.length; i++) {
        const [sx, sy, sz] = deckToScene({
          x: activeNozzles[i].x,
          y: activeNozzles[i].y,
          z: 0,
        })
        instanceMatrix.makeTranslation(sx, sy, sz)
        tipMesh.setMatrixAt(i, instanceMatrix)
      }
      tipMesh.instanceMatrix.needsUpdate = true
    }

    const liquidMesh = liquidMeshRef.current
    if (liquidMesh != null) {
      const volume = lerp(
        prevPipette?.volumePerTipUl ?? 0,
        nextPipette.volumePerTipUl,
        actionT
      )
      const height = hasTip && volume > 0 ? tipLiquidHeightMm(volume) : 0
      const showLiquid = height > 0.05 && activeNozzles.length > 0
      liquidMesh.visible = showLiquid
      liquidMesh.count = showLiquid ? activeNozzles.length : 0
      if (showLiquid) {
        if (Math.abs(height - lastLiquidHeightRef.current) > 0.05) {
          updateTipLiquidFrustum(liquidFrustum, height)
          lastLiquidHeightRef.current = height
        }
        const material = liquidMesh.material as MeshStandardMaterial
        const liquidColor =
          nextPipette.liquidColor ??
          prevPipette?.liquidColor ??
          SCENE_COLORS.liquidDefault
        material.color.set(liquidColor)
        for (let i = 0; i < activeNozzles.length; i++) {
          const [sx, sy, sz] = deckToScene({
            x: activeNozzles[i].x,
            y: activeNozzles[i].y,
            z: 0,
          })
          instanceMatrix.makeTranslation(sx, sy, sz)
          liquidMesh.setMatrixAt(i, instanceMatrix)
        }
        liquidMesh.instanceMatrix.needsUpdate = true
      }
    }
  })

  return (
    <group ref={groupRef}>
      {cadModel != null ? (
        <group ref={cadSeatRef}>
          <group rotation={DECK_FRAME_ROTATION}>
            <primitive object={cadModel.object} />
          </group>
        </group>
      ) : (
        <>
          <mesh ref={bodyRef} geometry={bodyGeometry}>
            <meshStandardMaterial
              color={SCENE_COLORS.pipetteBody}
              roughness={0.6}
            />
          </mesh>
          <mesh geometry={nozzleGeometry}>
            <meshStandardMaterial color={SCENE_COLORS.pipetteNozzle} />
          </mesh>
        </>
      )}
      <instancedMesh
        ref={liquidMeshRef}
        args={[liquidFrustum.geometry, undefined, maxInstances]}
        visible={false}
        frustumCulled={false}
      >
        <meshStandardMaterial
          color={SCENE_COLORS.liquidDefault}
          roughness={0.35}
        />
      </instancedMesh>
      <instancedMesh
        ref={tipMeshRef}
        args={[tipGeometry, undefined, maxInstances]}
        visible={false}
        frustumCulled={false}
        renderOrder={1}
      >
        <meshStandardMaterial
          color={SCENE_COLORS.tip}
          transparent
          opacity={0.42}
          depthWrite={false}
          roughness={0.4}
        />
      </instancedMesh>
    </group>
  )
}
