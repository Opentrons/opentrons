# Local 3D CAD Assets (Not Committed)

The 3D protocol visualizer (`protocol-visualization/src/organisms/Deck3D`) optionally loads CAD-derived `.glb` meshes from `.local-assets/cad/glb/` (served at `/cad-assets/` by `app/localCadAssetsPlugin.ts` during `make -C app dev`).

These meshes are **intentionally gitignored** (`.local-assets/` in the repo root `.gitignore`) because they are tessellated from internal SolidWorks STEP assemblies. Do not commit them.

## Quick Setup (Side-Channel `.glb` Bundle)

Place the `.glb` files in `<repo-root>/.local-assets/cad/glb/`:

Then start the desktop app dev server as usual (`make -C app dev`).

> **Note:** All CAD assets are optional. If `.local-assets/cad/glb/` is empty or missing individual files, the 3D view automatically falls back to procedural geometry for any missing asset.

## Rebuilding from STEP Files (Optional)

If you have the source `.STEP` files listed in `assets.json`, place them in `.local-assets/cad/raw/` and run the converter from `protocol-visualization/cad/`:

```bash
uv run convert.py
```
