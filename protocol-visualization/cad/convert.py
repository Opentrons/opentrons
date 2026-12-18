"""Convert internal Flex CAD STEP assemblies into GLB assets for the 3D protocol visualizer.

Inputs are local-only (never committed). By default they are read from
`.local-assets/cad/raw` and written to `.local-assets/cad/glb` at the repo root, both of
which are excluded from git.

Each asset is transformed from CAD space (Y-up, millimetres) into deck space
(x right, y back, z up, millimetres) using the anchor in `assets.json`:

    deck = R @ (cad - anchorCad),  R = [[1, 0, 0], [0, 0, -1], [0, 1, 0]]

Geometry is triangulated with OpenCASCADE. Every face keeps its own vertices and
normals, so smooth curved faces shade smoothly while hard edges stay sharp. Each solid
becomes a named node in the GLB. Colours are deliberately not baked in; the runtime
applies materials so the scene style stays in one place.

Usage (from protocol-visualization/cad):

    uv run python convert.py
    uv run python convert.py --only deck --linear-deflection 0.15
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import trimesh
from OCP.BRep import BRep_Tool
from OCP.BRepLib import BRepLib_ToolTriangulatedShape
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Shape

# deck = R @ (cad - anchor): CAD +x -> deck +x, CAD +z -> deck -y, CAD +y -> deck +z.
# This is a proper rotation (det = +1), so triangle winding is preserved.
CAD_TO_DECK = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, -1.0], [0.0, 1.0, 0.0]])

REPO_ROOT = Path(__file__).resolve().parents[2]
CAD_DIR = Path(__file__).resolve().parent
DEFAULT_RAW_DIR = REPO_ROOT / ".local-assets" / "cad" / "raw"
DEFAULT_OUT_DIR = REPO_ROOT / ".local-assets" / "cad" / "glb"

SOLID_NAME_PATTERN = re.compile(r"MANIFOLD_SOLID_BREP\s*\(\s*'([^']*)'")


@dataclass(frozen=True)
class AssetSpec:
    id: str
    source: str
    anchor_cad: tuple[float, float, float]


@dataclass
class MeshNode:
    name: str
    mesh: trimesh.Trimesh


def load_specs(config_path: Path) -> tuple[list[AssetSpec], dict[str, Any]]:
    config = json.loads(config_path.read_text())
    specs = [
        AssetSpec(
            id=entry["id"],
            source=entry["source"],
            anchor_cad=tuple(float(v) for v in entry["anchorCad"]),
        )
        for entry in config["assets"]
    ]
    return specs, config


def read_step_shape(path: Path) -> TopoDS_Shape:
    reader = STEPControl_Reader()
    status = reader.ReadFile(str(path))
    if status != IFSelect_RetDone:
        raise RuntimeError(f"Failed to read STEP file {path.name} (status {status})")
    reader.TransferRoots()
    return reader.OneShape()


def read_solid_names(path: Path) -> list[str]:
    # STEP entity order matches OpenCASCADE's solid order for these assemblies. The
    # names are only used when the counts agree; otherwise solids get generic names.
    return SOLID_NAME_PATTERN.findall(path.read_text(errors="ignore"))


def collect_solids(shape: TopoDS_Shape) -> list[TopoDS_Shape]:
    solids: list[TopoDS_Shape] = []
    explorer = TopExp_Explorer(shape, TopAbs_SOLID)
    while explorer.More():
        solids.append(explorer.Current())
        explorer.Next()
    return solids


def mesh_face(
    face: TopoDS_Shape,
) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """Returns (vertices, normals, faces) for one triangulated face in CAD space."""
    location = TopLoc_Location()
    triangulation = BRep_Tool.Triangulation_s(TopoDS.Face_s(face), location)
    if triangulation is None:
        return None
    transform = location.Transformation()
    node_count = triangulation.NbNodes()
    vertices = np.empty((node_count, 3))
    for i in range(1, node_count + 1):
        point = triangulation.Node(i).Transformed(transform)
        vertices[i - 1] = (point.X(), point.Y(), point.Z())

    if not triangulation.HasNormals():
        BRepLib_ToolTriangulatedShape.ComputeNormals_s(TopoDS.Face_s(face), triangulation)
    normals = np.empty((node_count, 3))
    for i in range(1, node_count + 1):
        direction = triangulation.Normal(i).Transformed(transform)
        normals[i - 1] = (direction.X(), direction.Y(), direction.Z())

    triangle_count = triangulation.NbTriangles()
    triangles = np.empty((triangle_count, 3), dtype=np.int64)
    for i in range(1, triangle_count + 1):
        a, b, c = triangulation.Triangle(i).Get()
        triangles[i - 1] = (a - 1, b - 1, c - 1)

    if face.Orientation() == TopAbs_REVERSED:
        normals = -normals
        triangles = triangles[:, ::-1]
    return vertices, normals, triangles


def mesh_solid(solid: TopoDS_Shape, anchor_cad: np.ndarray) -> trimesh.Trimesh | None:
    vertex_blocks: list[np.ndarray] = []
    normal_blocks: list[np.ndarray] = []
    face_blocks: list[np.ndarray] = []
    offset = 0
    explorer = TopExp_Explorer(solid, TopAbs_FACE)
    while explorer.More():
        result = mesh_face(explorer.Current())
        explorer.Next()
        if result is None:
            continue
        vertices, normals, triangles = result
        vertex_blocks.append(vertices)
        normal_blocks.append(normals)
        face_blocks.append(triangles + offset)
        offset += len(vertices)

    if not face_blocks:
        return None

    vertices = np.vstack(vertex_blocks)
    normals = np.vstack(normal_blocks)
    triangles = np.vstack(face_blocks)
    deck_vertices = (CAD_TO_DECK @ (vertices - anchor_cad).T).T
    deck_normals = (CAD_TO_DECK @ normals.T).T
    return trimesh.Trimesh(
        vertices=deck_vertices,
        faces=triangles,
        vertex_normals=deck_normals,
        process=False,
    )


def unique_name(name: str, taken: set[str]) -> str:
    candidate = name
    suffix = 2
    while candidate in taken:
        candidate = f"{name} ({suffix})"
        suffix += 1
    taken.add(candidate)
    return candidate


def convert_asset(
    spec: AssetSpec,
    raw_dir: Path,
    out_dir: Path,
    linear_deflection: float,
    angular_deflection: float,
    min_solid_size: float = 0.0,
) -> dict[str, Any]:
    source_path = raw_dir / spec.source
    if not source_path.exists():
        raise FileNotFoundError(f"Missing CAD source for {spec.id}: {source_path}")

    shape = read_step_shape(source_path)
    BRepMesh_IncrementalMesh(shape, linear_deflection, False, angular_deflection, True)

    solids = collect_solids(shape)
    if not solids:
        raise RuntimeError(f"No solids found in {spec.source}")

    text_names = read_solid_names(source_path)
    use_text_names = len(text_names) == len(solids)
    anchor = np.array(spec.anchor_cad)

    nodes: list[MeshNode] = []
    taken: set[str] = set()
    for index, solid in enumerate(solids):
        mesh = mesh_solid(solid, anchor)
        if mesh is None:
            continue
        # Drop small parts such as fasteners. They add file size and are not
        # visible at deck scale. The size is the bounding box diagonal, in mm.
        if min_solid_size > 0 and np.linalg.norm(mesh.bounds[1] - mesh.bounds[0]) < min_solid_size:
            continue
        raw_name = text_names[index].strip() if use_text_names else ""
        name = unique_name(raw_name or f"solid-{index + 1:02d}", taken)
        nodes.append(MeshNode(name=name, mesh=mesh))

    if not nodes:
        raise RuntimeError(f"No triangulated geometry produced for {spec.id}")

    scene = trimesh.Scene()
    for node in nodes:
        scene.add_geometry(node.mesh, node_name=node.name, geom_name=node.name)
    glb_path = out_dir / f"{spec.id}.glb"
    scene.export(str(glb_path), file_type="glb")

    all_vertices = np.vstack([node.mesh.vertices for node in nodes])
    triangle_total = sum(len(node.mesh.faces) for node in nodes)
    return {
        "id": spec.id,
        "file": glb_path.name,
        "source": spec.source,
        "anchorCad": list(spec.anchor_cad),
        "bbox": {
            "min": [round(float(v), 3) for v in all_vertices.min(axis=0)],
            "max": [round(float(v), 3) for v in all_vertices.max(axis=0)],
        },
        "triangles": int(triangle_total),
        "nodes": [
            {
                "name": node.name,
                "triangles": int(len(node.mesh.faces)),
                "bbox": {
                    "min": [round(float(v), 3) for v in node.mesh.bounds[0]],
                    "max": [round(float(v), 3) for v in node.mesh.bounds[1]],
                },
            }
            for node in nodes
        ],
        "nameSource": "step-text" if use_text_names else "generated",
    }


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW_DIR)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--config", type=Path, default=CAD_DIR / "assets.json")
    parser.add_argument("--only", action="append", default=[], help="Convert only this asset id (repeatable)")
    parser.add_argument("--linear-deflection", type=float, default=0.2, help="Tessellation tolerance in mm")
    parser.add_argument("--angular-deflection", type=float, default=0.35, help="Tessellation angle in radians")
    parser.add_argument(
        "--min-solid-size",
        type=float,
        default=0.0,
        help="Skip solids whose bounding box diagonal is below this many mm (0 keeps all)",
    )
    args = parser.parse_args(argv)

    specs, config = load_specs(args.config)
    if args.only:
        known = {spec.id for spec in specs}
        unknown = sorted(set(args.only) - known)
        if unknown:
            parser.error(f"Unknown asset id(s): {', '.join(unknown)}")
        specs = [spec for spec in specs if spec.id in args.only]

    args.out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = args.out_dir / "manifest.json"
    existing: dict[str, Any] = {}
    if manifest_path.exists():
        existing = {asset["id"]: asset for asset in json.loads(manifest_path.read_text())["assets"]}

    for spec in specs:
        print(f"Converting {spec.id} from {spec.source} ...", flush=True)
        entry = convert_asset(
            spec,
            args.raw_dir,
            args.out_dir,
            args.linear_deflection,
            args.angular_deflection,
            args.min_solid_size,
        )
        existing[spec.id] = entry
        bbox = entry["bbox"]
        print(
            f"  {entry['triangles']} triangles, {len(entry['nodes'])} nodes, "
            f"deck bbox min={bbox['min']} max={bbox['max']}",
            flush=True,
        )

    ordered = [existing[spec["id"]] for spec in config["assets"] if spec["id"] in existing]
    manifest = {
        "version": config["version"],
        "units": config["units"],
        "frame": config["deckFrame"],
        "assets": ordered,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"Wrote {manifest_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
