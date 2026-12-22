"""Visualize barcode scan data as interactive 3D scatter plots (Plotly).

Reads a CSV produced by the barcode scanning test and opens one 3D plot per
angle in the browser. The camera position from the CSV metadata is drawn in
green; scanned points are drawn in blue (or red when the "Barcode Check" column
is FALSE) and show X/Y/Z and the barcode on hover.

With --planes, points are grouped by Z and each height gets a translucent XY
plane so layers of the sweep are easy to separate. Each Z is its own legend
series; click a Z entry to hide or show that plane and its markers.

Expected CSV layout:
    - metadata rows, including one like "camera position = Point(x=.., y=.., z=..)"
    - optional "ANGLE = <n>" rows that start a new group of data rows
    - data rows: X, Y, Z, barcode[, barcode check (TRUE/FALSE)]

If the file has no "ANGLE" rows, all data rows are plotted together as one group.
"""

import argparse
import csv
import re
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import plotly.graph_objects as go

DEFAULT_FILE = "scan_files/barcode_data_tall_mount_2026-11-17T18:34:30.csv"
# Round Z to this many decimals when grouping points onto the same plane.
Z_PLANE_DECIMALS = 2
# Extra margin around the XY bounding box of each Z plane, in mm.
PLANE_MARGIN_MM = 2.0

Point3 = Tuple[float, float, float]
# One scan row: (x, y, z, barcode, barcode_ok)
ScanRow = Tuple[float, float, float, str, bool]
# Angle label -> scan rows. The key is None when the file has no ANGLE rows.
ScansByAngle = Dict[Optional[float], List[ScanRow]]

# Plotly camera presets. "yz" matches the original matplotlib script's
# view_init(elev=0, azim=0), which looks along the X axis.
VIEWS = {
    "yz": {"eye": dict(x=2.5, y=0.0, z=0.0), "up": dict(x=0, y=0, z=1)},
    "xz": {"eye": dict(x=0.0, y=-2.5, z=0.0), "up": dict(x=0, y=0, z=1)},
    "xy": {"eye": dict(x=0.0, y=0.0, z=2.5), "up": dict(x=0, y=1, z=0)},
    "iso": {"eye": dict(x=1.5, y=-1.5, z=1.0), "up": dict(x=0, y=0, z=1)},
}


def is_float(value: str) -> bool:
    """Return True if `value` can be parsed as a float."""
    try:
        float(value)
    except ValueError:
        return False
    return True


def read_csv_rows(path: Path) -> List[List[str]]:
    """Read every row of the CSV file."""
    with open(path, newline="") as f:
        return list(csv.reader(f))


def parse_camera_position(rows: List[List[str]]) -> Point3:
    """Find the "camera position = (x, y, z)" row and parse it.

    Accepts both "(233.0, 103.0, 494.9)" (str of opentrons Point) and
    "Point(x=233.0, y=103.0, z=494.9)".
    """
    for row in rows:
        line = ",".join(row)
        if line.lower().startswith("camera position"):
            values = re.findall(
                r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", line.split("=", 1)[1]
            )
            if len(values) < 3:
                raise ValueError(f"Could not parse 3 coordinates from: {line!r}")
            camera = float(values[0]), float(values[1]), float(values[2])
            print(f"camera position: {camera}")
            return camera
    raise ValueError("No 'camera position' row found in the CSV metadata.")


def split_scans_by_angle(rows: List[List[str]]) -> ScansByAngle:
    """Group data rows under the most recent "ANGLE = <n>" row.

    Rows are kept only if their first three cells are numbers, so metadata,
    the column header row, and blank lines are skipped automatically.
    """
    scans: ScansByAngle = {}
    current_angle: Optional[float] = None
    for row in rows:
        if not row:
            continue
        first_cell = row[0].strip()
        if first_cell.upper().startswith("ANGLE"):
            current_angle = float(first_cell.split()[-1])
            scans.setdefault(current_angle, [])
        elif len(row) >= 3 and all(is_float(cell) for cell in row[:3]):
            barcode = row[3] if len(row) > 3 else ""
            # "Barcode Check" column: an explicit FALSE marks a failed read.
            barcode_ok = not (len(row) > 4 and row[4].strip().upper() == "FALSE")
            scans.setdefault(current_angle, []).append(
                (float(row[0]), float(row[1]), float(row[2]), barcode, barcode_ok)
            )
    return scans


def group_points_by_z(points: List[ScanRow]) -> Dict[float, List[ScanRow]]:
    """Bucket points by rounded Z so float noise does not split one height."""
    by_z: Dict[float, List[ScanRow]] = defaultdict(list)
    for point in points:
        z = round(point[2], Z_PLANE_DECIMALS)
        by_z[z].append(point)
    return dict(sorted(by_z.items()))


def _z_legend_group(z: float) -> str:
    """Legend-group id shared by a Z plane and the markers on it."""
    return f"z-{z:g}"


def _add_z_plane(fig: go.Figure, z: float, points: List[ScanRow]) -> None:
    """Add a translucent XY rectangle at `z` spanning the points' XY extent."""
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    x0, x1 = min(xs) - PLANE_MARGIN_MM, max(xs) + PLANE_MARGIN_MM
    y0, y1 = min(ys) - PLANE_MARGIN_MM, max(ys) + PLANE_MARGIN_MM
    legendgroup = _z_legend_group(z)
    # Two triangles make a flat rectangle on the constant-Z plane.
    fig.add_trace(
        go.Mesh3d(
            x=[x0, x1, x1, x0],
            y=[y0, y0, y1, y1],
            z=[z, z, z, z],
            i=[0, 0],
            j=[1, 2],
            k=[2, 3],
            color="lightgray",
            opacity=0.35,
            name=f"Plane",
            legendgroup=legendgroup,
            legendgrouptitle_text=f"Z = {z:g}",
            hoverinfo="name",
            showlegend=True,
        )
    )


def _add_scan_markers(
    fig: go.Figure,
    points: List[ScanRow],
    *,
    snap_z: Optional[float] = None,
    showlegend: bool = True,
) -> None:
    """Add blue/red scatter traces for successful and failed barcode reads.

    When `snap_z` is set, every marker is drawn at that Z so the layer sits flat
    on its plane even if the encoder values differ by a few microns. Markers are
    listed in the legend (same as without --planes) and share that Z's legend
    group so toggling the plane hides them too.
    """
    legendgroup = _z_legend_group(snap_z) if snap_z is not None else None
    for barcode_ok, color, name in (
        (True, "steelblue", "Barcode read"),
        (False, "red", "Barcode not read"),
    ):
        group = [p for p in points if p[4] == barcode_ok]
        if not group:
            continue
        fig.add_trace(
            go.Scatter3d(
                x=[p[0] for p in group],
                y=[p[1] for p in group],
                z=[snap_z if snap_z is not None else p[2] for p in group],
                text=[p[3] for p in group],
                mode="markers",
                marker=dict(size=3, color=color),
                name=name,
                legendgroup=legendgroup if legendgroup is not None else name,
                legendgrouptitle_text=(
                    f"Z = {snap_z:g}" if snap_z is not None else None
                ),
                showlegend=showlegend,
                hovertemplate=(
                    "X: %{x:.2f}<br>Y: %{y:.2f}<br>Z: %{z:.2f}"
                    "<br>Barcode: %{text}<extra></extra>"
                ),
            )
        )


def build_figure(
    angle: Optional[float],
    points: List[ScanRow],
    camera: Point3,
    view: str,
    *,
    planes: bool = False,
) -> go.Figure:
    """Build a 3D scatter figure for one angle.

    When `planes` is True, points are split by Z and each height gets a
    translucent XY plane plus blue/red marker series. Each Z is a legend group;
    click any item in the group to show or hide that plane and its markers.
    """
    fig = go.Figure()

    # Camera position, highlighted in green.
    fig.add_trace(
        go.Scatter3d(
            x=[camera[0]],
            y=[camera[1]],
            z=[camera[2]],
            mode="markers",
            marker=dict(size=6, color="green"),
            name="Camera position",
            hovertemplate="X: %{x:.2f}<br>Y: %{y:.2f}<br>Z: %{z:.2f}<extra>Camera</extra>",
        )
    )

    if planes:
        for z, layer in group_points_by_z(points).items():
            _add_z_plane(fig, z, layer)
            # Blue/red series are listed in the legend, same as without --planes.
            _add_scan_markers(fig, layer, snap_z=z, showlegend=True)
    else:
        _add_scan_markers(fig, points, showlegend=True)

    title = (
        f"Barcode {args.barcode_type}"
        if angle is None
        else f"Barcode {args.barcode_type} - angle {angle:g}"
    )
    if planes:
        title = f"{title} (planes by Z)"
    layout: dict = {
        "title": title,
        "scene": dict(
            xaxis_title="X (mm)",
            yaxis_title="Y (mm)",
            zaxis_title="Z (mm)",
            camera=VIEWS[view],
        ),
    }
    if planes:
        # Clicking Plane / Barcode read / Barcode not read toggles the whole Z.
        layout["legend"] = dict(groupclick="togglegroup", title_text="Toggle Z planes")
    fig.update_layout(**layout)
    return fig


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "file",
        nargs="?",
        default=DEFAULT_FILE,
        help=f"CSV to plot (default {DEFAULT_FILE})",
    )
    parser.add_argument(
        "--view",
        choices=list(VIEWS),
        default="yz",
        help="initial camera view (default yz); you can still rotate the plot",
    )
    parser.add_argument(
        "--planes",
        action="store_true",
        help="group markers by Z and draw a translucent XY plane at each height",
    )
    parser.add_argument(
        "--html-dir",
        type=Path,
        default=None,
        help="save one HTML file per angle in this directory (default: the CSV's folder)",
    )
    parser.add_argument(
        "--no-show",
        action="store_true",
        help="only write the HTML files; do not open the plots in a browser",
    )
    parser.add_argument(
        "--barcode-type",
        choices=[
            "Code 128 17mil",
            "Code 128 7mil",
            "EAN13/UPS 13mil",
            "QR Code 15mil",
            "DataMatrix 20mil",
            "DataMatrix 30mil",
            "DataMatrix 40mil",
        ],
        default="Code 128 17mil",
        help="type of barcode to plot (default 1D)",
    )
    args = parser.parse_args()

    path = Path(args.file)
    rows = read_csv_rows(path)
    camera = parse_camera_position(rows)
    scans = split_scans_by_angle(rows)
    if not any(scans.values()):
        raise SystemExit(f"No scan data rows found in {path}.")

    html_dir = args.html_dir if args.html_dir is not None else path.parent
    html_dir.mkdir(parents=True, exist_ok=True)

    for angle, points in scans.items():
        fig = build_figure(angle, points, camera, args.view, planes=args.planes)
        label = "all" if angle is None else f"{angle:g}"
        suffix = "_planes" if args.planes else ""
        out_path = html_dir / f"{path.stem}_angle_{label}{suffix}.html"
        fig.write_html(out_path)
        print(f"Wrote {out_path}")
        if args.planes:
            z_heights = list(group_points_by_z(points))
            print(
                f"  Z planes ({len(z_heights)}): {', '.join(f'{z:g}' for z in z_heights)}"
            )
        if not args.no_show:
            fig.show()


if __name__ == "__main__":
    main()
