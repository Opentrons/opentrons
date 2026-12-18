import { Color, MeshStandardMaterial } from 'three'
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'

import { applyMaterialPreset } from '../scene/materials'

import type { Mesh, Object3D } from 'three'
import type { MaterialPreset } from '../scene/materials'

/**
 * GLB assets produced by protocol-visualization/cad from internal CAD. They are
 * optional: when an asset is missing (public builds, or CAD not converted), the
 * scene falls back to its procedural geometry.
 */
export const CAD_ASSET_IDS = {
  frame: 'frame',
  deck: 'deck',
  pipetteSingleChannel: 'pipette-single-channel',
  pipetteEightChannel: 'pipette-eight-channel',
  pipetteNinetySixChannel: 'pipette-ninety-six-channel',
  gripper: 'gripper',
  heaterShaker: 'heater-shaker',
  temperatureModule: 'temp-deck',
  magneticModule: 'magnetic-block',
  flexStacker: 'flex-stacker',
} as const

export type CadAssetId = (typeof CAD_ASSET_IDS)[keyof typeof CAD_ASSET_IDS]

export const DEFAULT_CAD_ASSET_BASE_URL = '/cad-assets/'

/**
 * GLB geometry is stored in deck millimetres (x right, y back, z up). This
 * rotation maps that into scene space exactly as `deckToScene` does:
 * (x, y, z) -> (x, z, -y). It is a rotation of -90 degrees about x.
 */
export const DECK_FRAME_ROTATION: [number, number, number] = [
  -Math.PI / 2,
  0,
  0,
]

const loadCache = new Map<string, Promise<Object3D | null>>()

/**
 * Loads a GLB asset once per URL. Resolves to null when the file is absent or
 * cannot be parsed, so callers can fall back to procedural geometry.
 */
/** Cache-buster incremented when CAD anchor calibrations or mesh simplifications change. */
const CAD_ASSET_VERSION = '3'

export function loadCadAsset(
  id: CadAssetId,
  baseUrl: string = DEFAULT_CAD_ASSET_BASE_URL
): Promise<Object3D | null> {
  const url = `${baseUrl}${id}.glb?v=${CAD_ASSET_VERSION}`
  const cached = loadCache.get(url)
  if (cached != null) return cached

  const request = new GLTFLoader()
    .loadAsync(url)
    .then(gltf => gltf.scene)
    .catch((): null => null)
  loadCache.set(url, request)
  return request
}

/** Test seam: forgets cached loads so tests can re-request the same URL. */
export function clearCadAssetCache(): void {
  loadCache.clear()
}

export interface CadNodeStyle {
  color?: string
  preset?: MaterialPreset
}

export interface CadMaterialOptions {
  preset?: MaterialPreset
  resolveNodeStyle?: (mesh: Mesh) => CadNodeStyle | null | undefined
}

export interface CadInstance {
  object: Object3D
  /** Materials owned by this instance. Callers may tint them per frame. */
  materials: MeshStandardMaterial[]
  /** Original base color for each material (parallel to `materials`), for per-frame tinting. */
  baseColors: Color[]
  dispose: () => void
}

/**
 * Makes a per-scene copy of a loaded asset with its own material in `color`.
 * Geometry is shared with the source and never disposed here, because it
 * belongs to the cached asset.
 */
export function instantiateCadAsset(
  source: Object3D,
  color: string,
  options?: CadMaterialOptions
): CadInstance {
  const object = source.clone(true)
  const materials: MeshStandardMaterial[] = []
  const baseColors: Color[] = []
  const defaultPreset = options?.preset ?? 'aluminum'
  object.traverse(node => {
    const mesh = node as Mesh
    if (!mesh.isMesh) return
    const nodeStyle = options?.resolveNodeStyle?.(mesh)
    const meshColor = nodeStyle?.color ?? color
    const preset = nodeStyle?.preset ?? defaultPreset
    const material = new MeshStandardMaterial({
      color: meshColor,
      roughness: 0.6,
      metalness: 0,
    })
    applyMaterialPreset(material, preset)
    mesh.material = material
    materials.push(material)
    baseColors.push(new Color(meshColor))
  })
  return {
    object,
    materials,
    baseColors,
    dispose: () => {
      materials.forEach(material => {
        material.dispose()
      })
    },
  }
}
