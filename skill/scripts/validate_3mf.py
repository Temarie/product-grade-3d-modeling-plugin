#!/usr/bin/env python3
"""Validate the package structure and core geometry of a 3MF file."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import stat
import zipfile
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

from mesh_audit import audit_triangles


ALLOWED_UNITS = {
    "micron",
    "millimeter",
    "centimeter",
    "inch",
    "foot",
    "meter",
}
UNIT_TO_MM = {
    "micron": 0.001,
    "millimeter": 1.0,
    "centimeter": 10.0,
    "inch": 25.4,
    "foot": 304.8,
    "meter": 1000.0,
}
MAX_3MF_ENTRIES = 1000
MAX_3MF_ENTRY_BYTES = 128 * 1024 * 1024
MAX_3MF_TOTAL_BYTES = 512 * 1024 * 1024
MAX_3MF_COMPRESSION_RATIO = 500
MAX_3MF_XML_BYTES = 64 * 1024 * 1024
MAX_3MF_OBJECTS = 100000
MAX_3MF_VERTICES = 5_000_000
MAX_3MF_TRIANGLES = 10_000_000
MAX_3MF_EXPANDED_TRIANGLES = 10_000_000
MAX_3MF_COMPONENT_DEPTH = 128
MAX_3MF_COMPONENT_VISITS = 100_000


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _safe_archive_name(name: str) -> bool:
    path = PurePosixPath(name)
    return (
        bool(name)
        and not path.is_absolute()
        and ".." not in path.parts
        and "\\" not in name
        and "\x00" not in name
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_transform(value: str | None) -> tuple[float, ...]:
    if value is None or not value.strip():
        return (
            1.0, 0.0, 0.0,
            0.0, 1.0, 0.0,
            0.0, 0.0, 1.0,
            0.0, 0.0, 0.0,
        )
    fields = value.split()
    if len(fields) != 12:
        raise ValueError("transform_must_have_12_values")
    transform = tuple(float(field) for field in fields)
    if not all(math.isfinite(field) for field in transform):
        raise ValueError("transform_contains_non_finite_value")
    return transform


def _transform_point(
    point: tuple[float, float, float],
    transform: tuple[float, ...],
) -> tuple[float, float, float]:
    x, y, z = point
    return (
        x * transform[0] + y * transform[3] + z * transform[6] + transform[9],
        x * transform[1] + y * transform[4] + z * transform[7] + transform[10],
        x * transform[2] + y * transform[5] + z * transform[8] + transform[11],
    )


def _compose_transform(
    outer: tuple[float, ...],
    inner: tuple[float, ...],
) -> tuple[float, ...]:
    origin = _transform_point(_transform_point((0.0, 0.0, 0.0), inner), outer)
    axes = []
    for point in ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)):
        transformed = _transform_point(_transform_point(point, inner), outer)
        axes.append(tuple(transformed[index] - origin[index] for index in range(3)))
    return (
        axes[0][0], axes[0][1], axes[0][2],
        axes[1][0], axes[1][1], axes[1][2],
        axes[2][0], axes[2][1], axes[2][2],
        origin[0], origin[1], origin[2],
    )


def _read_xml_part(
    package: zipfile.ZipFile,
    name: str,
    failures: list[str],
) -> bytes | None:
    try:
        info = package.getinfo(name)
        if info.file_size > MAX_3MF_XML_BYTES:
            failures.append(f"xml_part_too_large:{name}")
            return None
        payload = package.read(name)
    except (KeyError, OSError, RuntimeError, EOFError, zipfile.BadZipFile):
        failures.append(f"xml_part_unreadable:{name}")
        return None
    upper = payload.replace(b"\x00", b"").upper()
    if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
        failures.append(f"xml_dtd_or_entity_forbidden:{name}")
        return None
    return payload


def _find_model_path(
    package: zipfile.ZipFile,
    failures: list[str],
) -> str | None:
    names = set(package.namelist())
    if "_rels/.rels" in names:
        payload = _read_xml_part(package, "_rels/.rels", failures)
        if payload is None:
            return None
        try:
            relationships = ElementTree.fromstring(payload)
        except ElementTree.ParseError:
            failures.append("relationships_xml_invalid")
            return None
        for relationship in relationships:
            if _local_name(relationship.tag) != "Relationship":
                continue
            relationship_type = relationship.attrib.get("Type", "").lower()
            if "3dmodel" not in relationship_type:
                continue
            target = relationship.attrib.get("Target", "").lstrip("/")
            if target in names:
                return target
    candidates = sorted(name for name in names if name.lower().endswith(".model"))
    return candidates[0] if len(candidates) == 1 else None


def validate_3mf(
    path: str | Path,
    expected_objects: int | None = None,
    expected_build_items: int | None = None,
    minimum_resource_count: int | None = None,
    expected_dimensions_mm: list[float] | tuple[float, float, float] | None = None,
    dimension_tolerance_mm: float = 0.2,
) -> dict:
    model_path = Path(path)
    failures: list[str] = []
    if not model_path.is_file():
        return {
            "valid": False,
            "path": str(model_path),
            "failures": ["file_not_found"],
        }

    try:
        package = zipfile.ZipFile(model_path)
    except (OSError, zipfile.BadZipFile):
        return {
            "valid": False,
            "path": str(model_path),
            "sha256": _sha256(model_path),
            "failures": ["invalid_zip_container"],
        }

    unit = ""
    object_count = 0
    build_items = 0
    vertex_count = 0
    triangle_count = 0
    material_resource_count = 0
    dimensions = [0.0, 0.0, 0.0]

    with package:
        names = package.namelist()
        if len(names) != len(set(names)):
            failures.append("duplicate_archive_entry")
        infos = package.infolist()
        preflight_blocked = False
        total_uncompressed = 0
        if len(infos) > MAX_3MF_ENTRIES:
            failures.append("archive_entry_limit_exceeded")
            preflight_blocked = True
        for info in infos:
            if not _safe_archive_name(info.filename):
                failures.append(f"unsafe_archive_path:{info.filename}")
            unix_mode = info.external_attr >> 16
            if stat.S_ISLNK(unix_mode):
                failures.append(f"archive_symlink_not_allowed:{info.filename}")
            if info.flag_bits & 0x1:
                failures.append(f"encrypted_archive_entry:{info.filename}")
            if info.file_size > MAX_3MF_ENTRY_BYTES:
                failures.append(f"archive_entry_too_large:{info.filename}")
                preflight_blocked = True
            total_uncompressed += info.file_size
            if (
                info.compress_size
                and info.file_size / info.compress_size > MAX_3MF_COMPRESSION_RATIO
            ):
                failures.append(f"suspicious_compression_ratio:{info.filename}")
                preflight_blocked = True
        if total_uncompressed > MAX_3MF_TOTAL_BYTES:
            failures.append("archive_total_size_limit_exceeded")
            preflight_blocked = True
        if preflight_blocked:
            return {
                "valid": False,
                "path": str(model_path),
                "sha256": _sha256(model_path),
                "bytes": model_path.stat().st_size,
                "failures": failures,
                "model": {
                    "unit": "",
                    "objects": 0,
                    "build_items": 0,
                    "vertices": 0,
                    "triangles": 0,
                    "dimensions_mm": [0.0, 0.0, 0.0],
                },
            }

        for required in ("[Content_Types].xml", "_rels/.rels"):
            if required not in names:
                failures.append(f"required_package_part_missing:{required}")

        internal_model_path = _find_model_path(package, failures)
        if internal_model_path is None:
            failures.append("model_part_not_found")
        else:
            model_payload = _read_xml_part(
                package,
                internal_model_path,
                failures,
            )
            try:
                root = (
                    ElementTree.fromstring(model_payload)
                    if model_payload is not None
                    else None
                )
            except ElementTree.ParseError:
                root = None
                failures.append("model_xml_invalid")

            if root is not None:
                unit = root.attrib.get("unit", "millimeter").lower()
                if unit not in ALLOWED_UNITS:
                    failures.append(f"unsupported_unit:{unit}")
                if unit != "millimeter":
                    failures.append(f"unit_not_millimeter:{unit}")
                unit_scale = UNIT_TO_MM.get(unit, 1.0)

                object_ids: set[str] = set()
                mesh_objects: dict[str, tuple[tuple, ...]] = {}
                component_objects: dict[str, list[tuple[str, tuple[float, ...]]]] = {}
                resource_ids: set[str] = set()
                all_resource_ids: set[str] = set()
                for element in root.iter():
                    local = _local_name(element.tag)
                    if local in {"basematerials", "colorgroup", "texture2dgroup"}:
                        resource_id = element.attrib.get("id", "")
                        if not resource_id or resource_id in all_resource_ids:
                            failures.append(
                                f"invalid_or_duplicate_resource_id:{resource_id}"
                            )
                            continue
                        all_resource_ids.add(resource_id)
                        resource_ids.add(resource_id)
                        material_resource_count += 1
                for element in root.iter():
                    if _local_name(element.tag) != "object":
                        continue
                    if object_count >= MAX_3MF_OBJECTS:
                        failures.append("object_limit_exceeded")
                        break
                    object_id = element.attrib.get("id", "")
                    if not object_id or object_id in all_resource_ids:
                        failures.append(f"invalid_or_duplicate_object_id:{object_id}")
                    all_resource_ids.add(object_id)
                    object_ids.add(object_id)
                    object_count += 1
                    object_property_id = element.attrib.get("pid")
                    if (
                        object_property_id
                        and object_property_id not in resource_ids
                    ):
                        failures.append(
                            f"object_references_unknown_resource:"
                            f"object={object_id}:pid={object_property_id}"
                        )

                    mesh = next(
                        (
                            child
                            for child in element
                            if _local_name(child.tag) == "mesh"
                        ),
                        None,
                    )
                    components_element = next(
                        (
                            child
                            for child in element
                            if _local_name(child.tag) == "components"
                        ),
                        None,
                    )
                    if mesh is not None and components_element is not None:
                        failures.append(
                            f"object_has_mesh_and_components:{object_id}"
                        )
                        continue
                    if mesh is None and components_element is None:
                        failures.append(f"object_has_no_mesh_or_components:{object_id}")
                        continue
                    if mesh is None and components_element is not None:
                        components: list[tuple[str, tuple[float, ...]]] = []
                        for component in components_element:
                            if _local_name(component.tag) != "component":
                                continue
                            referenced = component.attrib.get("objectid", "")
                            try:
                                transform = _parse_transform(
                                    component.attrib.get("transform")
                                )
                            except ValueError as error:
                                failures.append(
                                    f"invalid_component_transform:object={object_id}:"
                                    f"{error}"
                                )
                                continue
                            components.append((referenced, transform))
                        if not components:
                            failures.append(f"components_missing:object={object_id}")
                        component_objects[object_id] = components
                        continue
                    vertices_element = next(
                        (
                            child
                            for child in mesh
                            if _local_name(child.tag) == "vertices"
                        ),
                        None,
                    )
                    triangles_element = next(
                        (
                            child
                            for child in mesh
                            if _local_name(child.tag) == "triangles"
                        ),
                        None,
                    )
                    vertices: list[tuple[float, float, float]] = []
                    if vertices_element is not None:
                        for vertex in vertices_element:
                            if _local_name(vertex.tag) != "vertex":
                                continue
                            try:
                                point = tuple(
                                    float(vertex.attrib[axis]) for axis in ("x", "y", "z")
                                )
                            except (KeyError, ValueError):
                                failures.append(
                                    f"invalid_vertex_coordinate:object={object_id}"
                                )
                                continue
                            if not all(math.isfinite(value) for value in point):
                                failures.append(
                                    f"non_finite_vertex_coordinate:object={object_id}"
                                )
                                continue
                            vertices.append(point)
                            if vertex_count + len(vertices) > MAX_3MF_VERTICES:
                                failures.append("vertex_limit_exceeded")
                                break
                    if not vertices:
                        failures.append(f"mesh_vertices_missing:object={object_id}")
                    vertex_count += len(vertices)

                    object_triangles = 0
                    object_geometry: list[tuple] = []
                    if triangles_element is not None:
                        for triangle in triangles_element:
                            if _local_name(triangle.tag) != "triangle":
                                continue
                            object_triangles += 1
                            if triangle_count + object_triangles > MAX_3MF_TRIANGLES:
                                failures.append("triangle_limit_exceeded")
                                break
                            try:
                                indices = [
                                    int(triangle.attrib[key])
                                    for key in ("v1", "v2", "v3")
                                ]
                            except (KeyError, ValueError):
                                failures.append(
                                    f"invalid_triangle_index:object={object_id}"
                                )
                                continue
                            if any(index < 0 or index >= len(vertices) for index in indices):
                                failure = (
                                    f"triangle_vertex_out_of_range:object={object_id}"
                                )
                                if failure not in failures:
                                    failures.append(failure)
                            if len(set(indices)) != 3:
                                failures.append(
                                    f"degenerate_triangle_index:object={object_id}"
                                )
                            elif all(0 <= index < len(vertices) for index in indices):
                                object_geometry.append(
                                    tuple(vertices[index] for index in indices)
                                )
                            property_id = triangle.attrib.get("pid")
                            if property_id and property_id not in resource_ids:
                                failure = (
                                    f"triangle_references_unknown_resource:"
                                    f"object={object_id}:pid={property_id}"
                                )
                                if failure not in failures:
                                    failures.append(failure)
                            for property_index in ("p1", "p2", "p3"):
                                if (
                                    property_index in triangle.attrib
                                    and property_id is None
                                    and object_property_id is None
                                ):
                                    failures.append(
                                        f"triangle_property_without_resource:"
                                        f"object={object_id}"
                                    )
                                    break
                    if object_triangles == 0:
                        failures.append(f"mesh_triangles_missing:object={object_id}")
                    triangle_count += object_triangles
                    mesh_objects[object_id] = tuple(object_geometry)

                for owner, components in component_objects.items():
                    for referenced, _transform in components:
                        if referenced not in object_ids:
                            failures.append(
                                f"component_references_unknown_object:"
                                f"object={owner}:target={referenced}"
                            )

                def expand_object(
                    object_id: str,
                    transform: tuple[float, ...],
                    stack: tuple[str, ...] = (),
                ) -> list[tuple]:
                    expansion_state["visits"] += 1
                    if expansion_state["visits"] > MAX_3MF_COMPONENT_VISITS:
                        if "component_expansion_visit_limit_exceeded" not in failures:
                            failures.append("component_expansion_visit_limit_exceeded")
                        expansion_state["blocked"] = True
                        return []
                    if len(stack) >= MAX_3MF_COMPONENT_DEPTH:
                        if "component_expansion_depth_limit_exceeded" not in failures:
                            failures.append("component_expansion_depth_limit_exceeded")
                        expansion_state["blocked"] = True
                        return []
                    if object_id in stack:
                        failures.append(f"component_cycle:{object_id}")
                        return []
                    if object_id in mesh_objects:
                        if len(mesh_objects[object_id]) > MAX_3MF_EXPANDED_TRIANGLES:
                            failures.append("expanded_triangle_limit_exceeded")
                            return []
                        return [
                            tuple(_transform_point(vertex, transform) for vertex in triangle)
                            for triangle in mesh_objects[object_id]
                        ]
                    expanded: list[tuple] = []
                    for child_id, child_transform in component_objects.get(object_id, []):
                        if expansion_state["blocked"]:
                            break
                        if child_id not in object_ids:
                            continue
                        expanded.extend(
                            expand_object(
                                child_id,
                                _compose_transform(transform, child_transform),
                                (*stack, object_id),
                            )
                        )
                        if len(expanded) > MAX_3MF_EXPANDED_TRIANGLES:
                            failures.append("expanded_triangle_limit_exceeded")
                            return []
                    return expanded

                build = next(
                    (
                        element
                        for element in root.iter()
                        if _local_name(element.tag) == "build"
                    ),
                    None,
                )
                built_triangles: list[tuple] = []
                expansion_state = {"visits": 0, "blocked": False}
                if build is not None:
                    for item in build:
                        if _local_name(item.tag) != "item":
                            continue
                        build_items += 1
                        object_id = item.attrib.get("objectid", "")
                        if object_id not in object_ids:
                            failures.append(
                                f"build_references_unknown_object:{object_id}"
                            )
                            continue
                        try:
                            transform = _parse_transform(item.attrib.get("transform"))
                        except ValueError as error:
                            failures.append(f"invalid_build_transform:{error}")
                            continue
                        built_triangles.extend(expand_object(object_id, transform))
                        if len(built_triangles) > MAX_3MF_EXPANDED_TRIANGLES:
                            failures.append("expanded_triangle_limit_exceeded")
                            built_triangles = []
                            break
                if build_items == 0:
                    failures.append("build_missing_or_empty")

                if build_items and not built_triangles:
                    failures.append("build_contains_no_geometry")
                if built_triangles:
                    scaled_triangles = [
                        tuple(
                            tuple(coordinate * unit_scale for coordinate in vertex)
                            for vertex in triangle
                        )
                        for triangle in built_triangles
                    ]
                    geometry = audit_triangles(scaled_triangles)
                    dimensions = geometry["mesh"]["dimensions_mm"]
                    failures.extend(
                        f"build_mesh:{failure}" for failure in geometry["failures"]
                    )

    if expected_objects is not None and object_count != expected_objects:
        failures.append("object_count_mismatch")
    if expected_build_items is not None:
        try:
            expected_build_count = int(expected_build_items)
        except (TypeError, ValueError):
            failures.append("invalid_expected_build_items")
        else:
            if expected_build_count < 0:
                failures.append("invalid_expected_build_items")
            elif build_items != expected_build_count:
                failures.append("build_item_count_mismatch")
    if minimum_resource_count is not None:
        try:
            expected_resource_minimum = int(minimum_resource_count)
        except (TypeError, ValueError):
            failures.append("invalid_minimum_resource_count")
        else:
            if expected_resource_minimum < 0:
                failures.append("invalid_minimum_resource_count")
            elif material_resource_count < expected_resource_minimum:
                failures.append("material_resource_count_below_minimum")
    if expected_dimensions_mm is not None:
        if len(expected_dimensions_mm) != 3:
            raise ValueError("expected_dimensions_mm must contain exactly three values")
        try:
            expected_dimensions = [
                float(value) for value in expected_dimensions_mm
            ]
        except (TypeError, ValueError):
            failures.append("invalid_expected_dimensions")
            expected_dimensions = []
        if expected_dimensions and not all(
            math.isfinite(value) and value >= 0 for value in expected_dimensions
        ):
            failures.append("invalid_expected_dimensions")
            expected_dimensions = []
        if not math.isfinite(dimension_tolerance_mm) or dimension_tolerance_mm < 0:
            failures.append("invalid_dimension_tolerance")
        elif expected_dimensions and any(
            abs(dimensions[index] - expected_dimensions[index])
            > dimension_tolerance_mm
            for index in range(3)
        ):
            failures.append("dimension_mismatch")

    return {
        "valid": not failures,
        "path": str(model_path),
        "sha256": _sha256(model_path),
        "bytes": model_path.stat().st_size,
        "failures": failures,
        "model": {
            "unit": unit,
            "objects": object_count,
            "build_items": build_items,
            "material_resources": material_resource_count,
            "vertices": vertex_count,
            "triangles": triangle_count,
            "dimensions_mm": dimensions,
        },
    }


def main() -> None:  # pragma: no cover - CLI wrapper
    parser = argparse.ArgumentParser(description="Validate a 3MF package and model.")
    parser.add_argument("model", type=Path)
    parser.add_argument("--expected-objects", type=int)
    parser.add_argument("--expected-build-items", type=int)
    parser.add_argument("--minimum-resource-count", type=int)
    parser.add_argument("--expected-dimensions-mm", nargs=3, type=float)
    parser.add_argument("--dimension-tolerance-mm", type=float, default=0.2)
    parser.add_argument("--output", type=Path)
    arguments = parser.parse_args()

    report = validate_3mf(
        arguments.model,
        expected_objects=arguments.expected_objects,
        expected_build_items=arguments.expected_build_items,
        minimum_resource_count=arguments.minimum_resource_count,
        expected_dimensions_mm=arguments.expected_dimensions_mm,
        dimension_tolerance_mm=arguments.dimension_tolerance_mm,
    )
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if arguments.output:
        arguments.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    raise SystemExit(0 if report["valid"] else 1)


if __name__ == "__main__":  # pragma: no cover
    main()
