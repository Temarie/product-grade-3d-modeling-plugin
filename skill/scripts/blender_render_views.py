"""Run inside Blender to render front, side, top, and isometric inspection views."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector


def _arguments() -> tuple[Path, Path]:
    separator = sys.argv.index("--")
    values = sys.argv[separator + 1 :]
    if len(values) != 2:
        raise SystemExit("usage: blender --background --python script -- model output_dir")
    return Path(values[0]).resolve(), Path(values[1]).resolve()


def _import_model(path: Path) -> None:
    suffix = path.suffix.lower()
    if suffix == ".stl":
        bpy.ops.wm.stl_import(filepath=str(path))
    elif suffix == ".obj":
        bpy.ops.wm.obj_import(filepath=str(path))
    elif suffix in {".ply"}:
        bpy.ops.wm.ply_import(filepath=str(path))
    else:
        raise SystemExit(f"unsupported render format: {suffix}")


def _bounds() -> tuple[Vector, Vector]:
    points = [
        obj.matrix_world @ Vector(corner)
        for obj in bpy.context.scene.objects
        if obj.type == "MESH"
        for corner in obj.bound_box
    ]
    if not points:
        raise SystemExit("no mesh objects imported")
    minimum = Vector(tuple(min(point[index] for point in points) for index in range(3)))
    maximum = Vector(tuple(max(point[index] for point in points) for index in range(3)))
    return minimum, maximum


def _look_at(camera: bpy.types.Object, target: Vector) -> None:
    camera.rotation_euler = (target - camera.location).to_track_quat("-Z", "Y").to_euler()


def main() -> None:
    source, output = _arguments()
    output.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    _import_model(source)

    minimum, maximum = _bounds()
    center = (minimum + maximum) / 2
    dimensions = maximum - minimum
    span = max(dimensions) or 1.0

    for obj in bpy.context.scene.objects:
        if obj.type == "MESH" and not obj.data.materials:
            material = bpy.data.materials.new(name="InspectionMaterial")
            material.diffuse_color = (0.8, 0.32, 0.08, 1.0)
            material.metallic = 0.0
            material.roughness = 0.62
            obj.data.materials.append(material)

    bpy.ops.object.light_add(type="SUN", location=center + Vector((span, -span, span)))
    key_light = bpy.context.object
    key_light.data.energy = 2.5
    key_light.rotation_euler = (math.radians(38), 0, math.radians(-28))
    bpy.ops.object.light_add(type="SUN", location=center + Vector((-span, span, span)))
    fill_light = bpy.context.object
    fill_light.data.energy = 1.0
    fill_light.rotation_euler = (math.radians(55), 0, math.radians(145))

    bpy.ops.object.camera_add()
    camera = bpy.context.object
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = span * 1.35
    bpy.context.scene.camera = camera

    scene = bpy.context.scene
    scene.render.engine = "BLENDER_EEVEE_NEXT"
    scene.render.resolution_x = 1200
    scene.render.resolution_y = 1200
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    if scene.world is None:
        scene.world = bpy.data.worlds.new(name="InspectionWorld")
    scene.world.color = (0.12, 0.12, 0.14)

    views = {
        "front": Vector((0, -span * 3, 0)),
        "right": Vector((span * 3, 0, 0)),
        "top": Vector((0, 0, span * 3)),
        "isometric": Vector((span * 2, -span * 2, span * 1.6)),
    }
    for name, offset in views.items():
        camera.location = center + offset
        _look_at(camera, center)
        scene.render.filepath = str(output / f"{name}.png")
        bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    main()
