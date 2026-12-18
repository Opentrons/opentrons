import { createContext, useContext, useEffect, useMemo, useState } from 'react'

import {
  DEFAULT_CAD_ASSET_BASE_URL,
  instantiateCadAsset,
  loadCadAsset,
} from './cadAssets'

import type { Object3D } from 'three'
import type { CadAssetId, CadInstance, CadMaterialOptions } from './cadAssets'

/** Where GLB assets are served from. Provided by Deck3DView. */
export const CadAssetBaseUrlContext = createContext<string>(
  DEFAULT_CAD_ASSET_BASE_URL
)

/**
 * Loads a CAD asset and returns a per-component instance in `color`. Returns
 * null while loading, when `id` is null, or when the asset is unavailable. The
 * caller should keep its procedural geometry for those cases.
 */
export function useCadInstance(
  id: CadAssetId | null,
  color: string,
  options?: CadMaterialOptions
): CadInstance | null {
  const baseUrl = useContext(CadAssetBaseUrlContext)
  const [source, setSource] = useState<Object3D | null>(null)

  useEffect(() => {
    if (id == null) {
      setSource(null)
      return
    }
    let active = true
    void loadCadAsset(id, baseUrl).then(loaded => {
      if (active) setSource(loaded)
    })
    return () => {
      active = false
    }
  }, [id, baseUrl])

  const instance = useMemo(
    () => (source == null ? null : instantiateCadAsset(source, color, options)),
    [source, color, options]
  )

  useEffect(() => {
    return () => {
      instance?.dispose()
    }
  }, [instance])

  return instance
}
