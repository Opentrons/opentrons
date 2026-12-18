import { CanvasTexture, RepeatWrapping } from 'three'

import type { MeshStandardMaterial } from 'three'

export type MaterialPreset = 'aluminum' | 'matte' | 'nickel' | 'plastic'

interface PresetConfig {
  roughness: number
  metalness: number
  bumpScale: number
  textureKind: 'brushed' | 'matte' | null
}

const PRESET_CONFIGS: Record<MaterialPreset, PresetConfig> = {
  // Satin brushed anodized aluminum (Flex enclosure sides, deck slots, gantry, module shells)
  aluminum: {
    roughness: 0.42,
    metalness: 0.28,
    bumpScale: 0.18,
    textureKind: 'brushed',
  },
  // Bead-blasted matte charcoal/anodized surfaces (Flex front bezel, trash bin, module tops, pipette faceplates)
  matte: {
    roughness: 0.72,
    metalness: 0.08,
    bumpScale: 0.14,
    textureKind: 'matte',
  },
  // Warm satin nickel-silver (Magnetic Block posts)
  nickel: {
    roughness: 0.34,
    metalness: 0.48,
    bumpScale: 0.12,
    textureKind: 'brushed',
  },
  // Smooth polypropylene labware
  plastic: {
    roughness: 0.5,
    metalness: 0.02,
    bumpScale: 0,
    textureKind: null,
  },
}

const textureCache = new Map<'brushed' | 'matte', CanvasTexture | null>()

/** Deterministic pseudo-random generator so procedural textures never flicker. */
function mulberry32(seed: number): () => number {
  let state = seed >>> 0
  return () => {
    state = (state + 0x6d2b79f5) >>> 0
    let t = Math.imul(state ^ (state >>> 15), 1 | state)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

/**
 * Creates a lightweight, tileable procedural grayscale texture for subtle
 * surface finish (brushed aluminum streaks or fine matte bead-blast grain).
 * Returns null in environments without 2D canvas support (e.g. jsdom).
 */
export function getSurfaceTexture(
  kind: 'brushed' | 'matte'
): CanvasTexture | null {
  if (textureCache.has(kind)) {
    return textureCache.get(kind) ?? null
  }
  if (typeof document === 'undefined') {
    textureCache.set(kind, null)
    return null
  }
  const canvas = document.createElement('canvas')
  canvas.width = 128
  canvas.height = 128
  const ctx = canvas.getContext('2d')
  if (ctx == null) {
    textureCache.set(kind, null)
    return null
  }

  const rand = mulberry32(kind === 'brushed' ? 0x51a7e1 : 0x9b3c4d)
  const imageData = ctx.createImageData(128, 128)
  const { data } = imageData

  if (kind === 'brushed') {
    for (let y = 0; y < 128; y++) {
      // Subtle horizontal brushed-aluminum streak per row
      const rowBase = 236 + Math.floor((rand() - 0.5) * 18)
      for (let x = 0; x < 128; x++) {
        const micro = Math.floor((rand() - 0.5) * 8)
        const v = Math.max(210, Math.min(252, rowBase + micro))
        const i = (y * 128 + x) * 4
        data[i] = v
        data[i + 1] = v
        data[i + 2] = v
        data[i + 3] = 255
      }
    }
  } else {
    for (let i = 0; i < 128 * 128; i++) {
      // Fine bead-blasted matte grain
      const v = 232 + Math.floor((rand() - 0.5) * 20)
      const idx = i * 4
      data[idx] = v
      data[idx + 1] = v
      data[idx + 2] = v
      data[idx + 3] = 255
    }
  }

  ctx.putImageData(imageData, 0, 0)
  const texture = new CanvasTexture(canvas)
  texture.wrapS = RepeatWrapping
  texture.wrapT = RepeatWrapping
  texture.repeat.set(kind === 'brushed' ? 3 : 4, kind === 'brushed' ? 3 : 4)
  texture.needsUpdate = true

  textureCache.set(kind, texture)
  return texture
}

/**
 * Applies a representative surface finish preset (roughness, metalness, and
 * subtle procedural bump/albedo modulation) to a MeshStandardMaterial.
 */
export function applyMaterialPreset(
  material: MeshStandardMaterial,
  preset: MaterialPreset
): void {
  const config = PRESET_CONFIGS[preset]
  material.roughness = config.roughness
  material.metalness = config.metalness
  if (config.textureKind != null) {
    const tex = getSurfaceTexture(config.textureKind)
    if (tex != null) {
      material.map = tex
      material.bumpMap = tex
      material.bumpScale = config.bumpScale
    }
  }
}
