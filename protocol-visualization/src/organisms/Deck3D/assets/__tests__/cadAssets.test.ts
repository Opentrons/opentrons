import {
  BoxGeometry,
  Euler,
  Group,
  Mesh,
  MeshBasicMaterial,
  MeshStandardMaterial,
  Vector3,
} from 'three'
import { describe, expect, it } from 'vitest'

import { deckToScene } from '../../geometry/math'
import {
  CAD_ASSET_IDS,
  DECK_FRAME_ROTATION,
  instantiateCadAsset,
  loadCadAsset,
} from '../cadAssets'

describe('DECK_FRAME_ROTATION', () => {
  it('maps deck GLB geometry into scene space exactly like deckToScene', () => {
    const rotation = new Euler(...DECK_FRAME_ROTATION)
    const samples = [
      { x: 1, y: 2, z: 3 },
      { x: -204.31, y: -76.59, z: 0 },
      { x: 652, y: 539.5, z: 40 },
    ]
    samples.forEach(point => {
      const rotated = new Vector3(point.x, point.y, point.z).applyEuler(
        rotation
      )
      const expected = deckToScene(point)
      expect(rotated.x).toBeCloseTo(expected[0], 6)
      expect(rotated.y).toBeCloseTo(expected[1], 6)
      expect(rotated.z).toBeCloseTo(expected[2], 6)
    })
  })
})

describe('instantiateCadAsset', () => {
  function makeSource(): Group {
    const group = new Group()
    const mesh = new Mesh(
      new BoxGeometry(1, 1, 1),
      new MeshBasicMaterial({ color: 'white' })
    )
    group.add(mesh)
    return group
  }

  it('gives each instance its own standard material and shares geometry', () => {
    const source = makeSource()
    const sourceMesh = source.children[0] as Mesh

    const first = instantiateCadAsset(source, '#123456')
    const second = instantiateCadAsset(source, '#abcdef')

    expect(first.materials).toHaveLength(1)
    expect(first.materials[0]).toBeInstanceOf(MeshStandardMaterial)
    expect(first.materials[0]).not.toBe(second.materials[0])
    expect(first.materials[0].color.getHexString()).toBe('123456')

    const firstMesh = first.object.children[0] as Mesh
    expect(firstMesh.geometry).toBe(sourceMesh.geometry)
    expect(firstMesh.material).toBe(first.materials[0])

    // The cached source keeps its original material.
    expect(sourceMesh.material).toBeInstanceOf(MeshBasicMaterial)
  })

  it('disposes its own materials without throwing', () => {
    const instance = instantiateCadAsset(makeSource(), '#ffffff')
    expect(() => {
      instance.dispose()
    }).not.toThrow()
  })
})

describe('loadCadAsset', () => {
  it('resolves to null when the asset is unreachable, so callers fall back', async () => {
    const result = await loadCadAsset(
      CAD_ASSET_IDS.deck,
      'http://127.0.0.1:1/cad-assets/'
    )
    expect(result).toBeNull()
  })
})
