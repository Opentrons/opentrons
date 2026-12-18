import fs from 'fs'
import path from 'path'

import type { Plugin } from 'vite'

/** Where `protocol-visualization/cad` writes converted GLB files. Git-ignored. */
export const LOCAL_CAD_ASSET_DIR = path.resolve('../.local-assets/cad/glb')
/** URL prefix the 3D scene loads GLB assets from. */
export const CAD_ASSET_URL_PREFIX = '/cad-assets'

/**
 * Dev server only. Serves internal CAD GLB files at `/cad-assets/<id>.glb` so the
 * 3D view can use them. Missing files fall through to Vite's handling, and the
 * scene then uses its procedural geometry. Public builds never include CAD data.
 */
export function serveLocalCadAssets(): Plugin {
  return {
    name: 'serve-local-cad-assets',
    apply: 'serve',
    configureServer(server) {
      server.middlewares.use(CAD_ASSET_URL_PREFIX, (req, res, next) => {
        const requested = path.basename((req.url ?? '').split('?')[0] ?? '')
        const filePath = path.join(LOCAL_CAD_ASSET_DIR, requested)
        if (!requested.endsWith('.glb') || !fs.existsSync(filePath)) {
          next()
          return
        }
        res.setHeader('Content-Type', 'model/gltf-binary')
        res.setHeader('Cache-Control', 'no-store')
        fs.createReadStream(filePath).pipe(res)
      })
    },
  }
}
