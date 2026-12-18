#!/usr/bin/env python3
"""Render front, right, top, and isometric preview PNGs without Blender or OpenSCAD.

This script is added by the DeepSeek Harness plugin that bundles the upstream
product-grade 3D modeling skill. It uses only the Python standard library plus
Pillow, so it works on machines that have no external CAD or renderer. The
images are a visual aid for inspection, not a substitute for the gates in
verification-gates.md: they do not prove topology, fit, or readability by CAD
software.
"""

from __future__ import annotations

import argparse
import json
import math
import struct
from pathlib import Path

try:  # Pillow is part of the workspace Python; keep the failure readable elsewhere.
    from PIL import Image, ImageDraw
except ImportError as error:  # pragma: no cover - environment dependent
    Image = None
    ImageDraw = None
    _PIL_ERROR = error
else:
    _PIL_ERROR = None

VIEWS = ("front", "right", "top", "isometric")

# Camera basis: u (screen right), v (screen up), w (view direction, toward the viewer).
_CAMERAS = {
    "front": ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, 1.0, 0.0)),
    "right": ((0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0)),
    "top": ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
}


def _normalize(vector: tuple[float, float, float]) -> tuple[float, float, float]:
    length = math.sqrt(sum(component * component for component in vector))
    if length == 0:
        return (0.0, 0.0, 0.0)
    return tuple(component / length for component in vector)  # type: ignore[return-value]


def _cross(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _dot(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _isometric_basis() -> tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]:
    view = _normalize((1.0, -1.0, 1.0))
    right = _normalize(_cross((0.0, 0.0, 1.0), view))
    up = _normalize(_cross(view, right))
    return right, up, view


def _cameras() -> dict[str, tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]]:
    cameras = dict(_CAMERAS)
    cameras["isometric"] = _isometric_basis()
    return cameras


def load_stl(path: Path) -> list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]]:
    """Return triangles from a binary or ASCII STL file."""
    data = path.read_bytes()
    if len(data) >= 84:
        count = struct.unpack_from("<I", data, 80)[0]
        if 84 + count * 50 == len(data):
            triangles = []
            for index in range(count):
                values = struct.unpack_from("<12f", data, 84 + index * 50)
                triangles.append((values[3:6], values[6:9], values[9:12]))
            return triangles
    text = data.decode("utf-8", errors="replace")
    triangles = []
    vertices: list[tuple[float, float, float]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("vertex "):
            parts = stripped.split()
            if len(parts) >= 4:
                vertices.append((float(parts[1]), float(parts[2]), float(parts[3])))
                if len(vertices) == 3:
                    triangles.append((vertices[0], vertices[1], vertices[2]))
                    vertices = []
    return triangles


def load_obj(path: Path) -> list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]]:
    """Return triangles from an OBJ file (polygons fan-triangulated)."""
    points: list[tuple[float, float, float]] = []
    triangles = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if stripped.startswith("v "):
            parts = stripped.split()
            if len(parts) >= 4:
                points.append((float(parts[1]), float(parts[2]), float(parts[3])))
        elif stripped.startswith("f "):
            indices = []
            for token in stripped.split()[1:]:
                raw = token.split("/")[0]
                try:
                    value = int(raw)
                except ValueError:
                    continue
                indices.append(value - 1 if value > 0 else len(points) + value)
            for position in range(1, len(indices) - 1):
                try:
                    triangles.append((points[indices[0]], points[indices[position]], points[indices[position + 1]]))
                except IndexError:
                    continue
    return triangles


def load_triangles(path: Path) -> list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]]:
    suffix = path.suffix.lower()
    if suffix == ".obj":
        return load_obj(path)
    return load_stl(path)


def render(model: str | Path, output_directory: str | Path, views: list[str] | None = None, size: int = 900) -> dict:
    model_path = Path(model).resolve()
    output = Path(output_directory).resolve()
    selected = [view for view in (views or list(VIEWS)) if view in VIEWS]
    if not model_path.is_file():
        return {"valid": False, "failures": ["model_not_found"]}
    if not selected:
        return {"valid": False, "failures": ["no_valid_views"]}
    if Image is None or ImageDraw is None:
        return {"valid": False, "failures": [f"pillow_unavailable:{_PIL_ERROR}"]}
    try:
        triangles = load_triangles(model_path)
    except (OSError, ValueError, struct.error) as error:
        return {"valid": False, "failures": [f"model_unreadable:{error}"]}
    if not triangles:
        return {"valid": False, "failures": ["no_triangles"]}

    xs = [point[0] for triangle in triangles for point in triangle]
    ys = [point[1] for triangle in triangles for point in triangle]
    zs = [point[2] for triangle in triangles for point in triangle]
    bounds = {
        "min": [min(xs), min(ys), min(zs)],
        "max": [max(xs), max(ys), max(zs)],
        "size": [max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs)],
    }
    light = _normalize((0.35, -0.55, 0.75))
    base = (214, 108, 42)
    dark = (86, 42, 16)
    background = (250, 250, 248)

    output.mkdir(parents=True, exist_ok=True)
    images: list[str] = []
    cameras = _cameras()
    for name in selected:
        right, up, view = cameras[name]
        projected = []
        for triangle in triangles:
            normal = _normalize(_cross(
                tuple(triangle[1][i] - triangle[0][i] for i in range(3)),  # type: ignore[arg-type]
                tuple(triangle[2][i] - triangle[0][i] for i in range(3)),  # type: ignore[arg-type]
            ))
            intensity = abs(_dot(normal, light))
            shade = tuple(int(dark[i] + (base[i] - dark[i]) * (0.35 + 0.65 * intensity)) for i in range(3))
            points_2d = []
            depth = 0.0
            for point in triangle:
                points_2d.append((_dot(point, right), _dot(point, up)))
                depth += _dot(point, view)
            projected.append((depth, points_2d, shade))
        us = [point[0] for _, polygon, _ in projected for point in polygon]
        vs = [point[1] for _, polygon, _ in projected for point in polygon]
        min_u, max_u, min_v, max_v = min(us), max(us), min(vs), max(vs)
        span = max(max_u - min_u, max_v - min_v, 1e-9)
        margin = 0.08 * size
        scale = (size - 2 * margin) / span
        offset_u = (size - (max_u - min_u) * scale) / 2 - min_u * scale
        offset_v = (size - (max_v - min_v) * scale) / 2 - min_v * scale
        image = Image.new("RGB", (size, size), background)
        draw = ImageDraw.Draw(image)
        projected.sort(key=lambda item: item[0])
        for _, polygon, shade in projected:
            pixels = [(offset_u + point[0] * scale, size - (offset_v + point[1] * scale)) for point in polygon]
            draw.polygon(pixels, fill=shade)
        target = output / f"{name}.png"
        image.save(target)
        images.append(str(target))

    report = {
        "valid": True,
        "renderer": "preview_render.py (orthographic, Pillow)",
        "model": str(model_path),
        "output_directory": str(output),
        "images": images,
        "triangle_count": len(triangles),
        "bounds": bounds,
        "warnings": ["preview_only_not_a_cad_gate"],
    }
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Render preview PNGs for an STL or OBJ model without CAD tools.")
    parser.add_argument("model", type=Path)
    parser.add_argument("output_directory", type=Path)
    parser.add_argument("--size", type=int, default=900)
    parser.add_argument("--views", nargs="+", choices=VIEWS, default=list(VIEWS))
    parser.add_argument("--report", type=Path)
    arguments = parser.parse_args()
    report = render(arguments.model, arguments.output_directory, arguments.views, arguments.size)
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if arguments.report:
        arguments.report.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    raise SystemExit(0 if report["valid"] else 1)


if __name__ == "__main__":  # pragma: no cover - CLI wrapper
    main()
