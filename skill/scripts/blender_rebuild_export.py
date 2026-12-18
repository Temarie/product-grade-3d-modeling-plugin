"""Run inside Blender to export all mesh objects from an opened .blend source."""

from __future__ import annotations

import sys
from pathlib import Path

import bpy


def main() -> None:
    values = sys.argv[sys.argv.index("--") + 1 :]
    if len(values) != 1:
        raise SystemExit("usage: blender source.blend --python helper -- output.stl")
    output = Path(values[0]).resolve()
    meshes = [item for item in bpy.context.scene.objects if item.type == "MESH"]
    if not meshes:
        raise SystemExit("no mesh objects in blend source")
    for item in bpy.context.selected_objects:
        item.select_set(False)
    for item in meshes:
        item.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.wm.stl_export(
        filepath=str(output),
        export_selected_objects=True,
        ascii_format=False,
    )


main()
