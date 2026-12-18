#!/usr/bin/env python3
"""Audit ASCII or binary STL geometry using only the Python standard library."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


Vertex = tuple[float, float, float]
Triangle = tuple[Vertex, Vertex, Vertex]
MAX_STL_BYTES = 256 * 1024 * 1024
MAX_STL_FACETS = 5_000_000


@dataclass(frozen=True)
class ParsedStl:
    format: str
    triangles: tuple[Triangle, ...]


class UnionFind:
    def __init__(self, size: int) -> None:
        self.parent = list(range(size))
        self.rank = [0] * size

    def find(self, item: int) -> int:
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def union(self, left: int, right: int) -> None:
        left_root = self.find(left)
        right_root = self.find(right)
        if left_root == right_root:
            return
        if self.rank[left_root] < self.rank[right_root]:
            left_root, right_root = right_root, left_root
        self.parent[right_root] = left_root
        if self.rank[left_root] == self.rank[right_root]:
            self.rank[left_root] += 1


def _round_vertex(vertex: Vertex) -> Vertex:
    return tuple(round(value, 6) for value in vertex)


def _edge(left: Vertex, right: Vertex) -> tuple[Vertex, Vertex]:
    return tuple(sorted((_round_vertex(left), _round_vertex(right))))


def _face_key(triangle: Triangle) -> tuple[Vertex, Vertex, Vertex]:
    return tuple(sorted(_round_vertex(vertex) for vertex in triangle))


def _triangle_area(triangle: Triangle) -> float:
    first, second, third = triangle
    ab = tuple(second[index] - first[index] for index in range(3))
    ac = tuple(third[index] - first[index] for index in range(3))
    cross = (
        ab[1] * ac[2] - ab[2] * ac[1],
        ab[2] * ac[0] - ab[0] * ac[2],
        ab[0] * ac[1] - ab[1] * ac[0],
    )
    return math.sqrt(sum(value * value for value in cross)) / 2.0


def _signed_volume(triangles: Iterable[Triangle]) -> float:
    total = 0.0
    for first, second, third in triangles:
        total += (
            first[0] * (second[1] * third[2] - second[2] * third[1])
            - first[1] * (second[0] * third[2] - second[2] * third[0])
            + first[2] * (second[0] * third[1] - second[1] * third[0])
        )
    return total / 6.0


def _parse_binary(payload: bytes) -> ParsedStl:
    if len(payload) < 84:
        raise ValueError("binary_stl_too_short")
    facet_count = struct.unpack_from("<I", payload, 80)[0]
    if facet_count > MAX_STL_FACETS:
        raise ValueError("stl_facet_limit_exceeded")
    expected_size = 84 + facet_count * 50
    if len(payload) != expected_size:
        raise ValueError(
            f"binary_stl_size_mismatch:expected={expected_size}:actual={len(payload)}"
        )

    triangles: list[Triangle] = []
    offset = 84
    for _ in range(facet_count):
        values = struct.unpack_from("<12fH", payload, offset)
        triangles.append(
            (
                (values[3], values[4], values[5]),
                (values[6], values[7], values[8]),
                (values[9], values[10], values[11]),
            )
        )
        offset += 50
    return ParsedStl("binary", tuple(triangles))


def _parse_ascii(payload: bytes) -> ParsedStl:
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError("unrecognized_stl_encoding") from error

    vertices: list[Vertex] = []
    for raw_line in text.splitlines():
        fields = raw_line.strip().split()
        if len(fields) == 4 and fields[0].lower() == "vertex":
            try:
                vertices.append(tuple(float(value) for value in fields[1:4]))
            except ValueError as error:
                raise ValueError("invalid_ascii_stl_vertex") from error

    if not vertices or len(vertices) % 3:
        raise ValueError("invalid_ascii_stl_triangle_count")
    if len(vertices) // 3 > MAX_STL_FACETS:
        raise ValueError("stl_facet_limit_exceeded")
    triangles = [
        (vertices[index], vertices[index + 1], vertices[index + 2])
        for index in range(0, len(vertices), 3)
    ]
    return ParsedStl("ascii", tuple(triangles))


def parse_stl(path: Path) -> ParsedStl:
    size = path.stat().st_size
    if size > MAX_STL_BYTES:
        raise ValueError("stl_size_limit_exceeded")
    payload = path.read_bytes()
    if len(payload) >= 84:
        facet_count = struct.unpack_from("<I", payload, 80)[0]
        if 84 + facet_count * 50 == len(payload):
            return _parse_binary(payload)
    return _parse_ascii(payload)


def _component_count(triangles: tuple[Triangle, ...]) -> int:
    if not triangles:
        return 0
    union_find = UnionFind(len(triangles))
    edge_owners: dict[tuple[Vertex, Vertex], int] = {}
    for triangle_index, triangle in enumerate(triangles):
        for edge in (
            _edge(triangle[0], triangle[1]),
            _edge(triangle[1], triangle[2]),
            _edge(triangle[2], triangle[0]),
        ):
            previous_owner = edge_owners.get(edge)
            if previous_owner is None:
                edge_owners[edge] = triangle_index
            else:
                union_find.union(previous_owner, triangle_index)
    return len({union_find.find(index) for index in range(len(triangles))})


def audit_triangles(
    triangles: Iterable[Triangle],
    expected_components: int | None = None,
    expected_dimensions_mm: list[float] | tuple[float, float, float] | None = None,
    dimension_tolerance_mm: float = 0.2,
) -> dict:
    triangle_tuple = tuple(triangles)
    failures: list[str] = []
    if (
        not math.isfinite(dimension_tolerance_mm)
        or dimension_tolerance_mm < 0
    ):
        failures.append("invalid_dimension_tolerance")
    all_vertices = [vertex for triangle in triangle_tuple for vertex in triangle]
    finite = all(math.isfinite(value) for vertex in all_vertices for value in vertex)
    if not finite:
        failures.append("non_finite_coordinate")

    if all_vertices:
        minimum = [min(vertex[index] for vertex in all_vertices) for index in range(3)]
        maximum = [max(vertex[index] for vertex in all_vertices) for index in range(3)]
        dimensions = [maximum[index] - minimum[index] for index in range(3)]
    else:
        minimum = maximum = dimensions = [0.0, 0.0, 0.0]

    edge_counts: Counter[tuple[Vertex, Vertex]] = Counter()
    directed_edges: Counter[tuple[Vertex, Vertex]] = Counter()
    face_counts: Counter[tuple[Vertex, Vertex, Vertex]] = Counter()
    degenerate_faces = 0
    for triangle in triangle_tuple:
        rounded = tuple(_round_vertex(vertex) for vertex in triangle)
        face_counts[_face_key(triangle)] += 1
        if _triangle_area(triangle) <= 1e-10:
            degenerate_faces += 1
        for left, right in (
            (rounded[0], rounded[1]),
            (rounded[1], rounded[2]),
            (rounded[2], rounded[0]),
        ):
            edge_counts[_edge(left, right)] += 1
            directed_edges[(left, right)] += 1

    boundary_edges = sum(count == 1 for count in edge_counts.values())
    non_manifold_edges = sum(count > 2 for count in edge_counts.values())
    inconsistent_edges = sum(
        count == 2
        and (
            directed_edges[(edge[0], edge[1])] != 1
            or directed_edges[(edge[1], edge[0])] != 1
        )
        for edge, count in edge_counts.items()
    )
    duplicate_faces = sum(count - 1 for count in face_counts.values() if count > 1)
    components = _component_count(triangle_tuple)
    signed_volume = _signed_volume(triangle_tuple)

    if not triangle_tuple:
        failures.append("empty_mesh")
    if boundary_edges:
        failures.append("boundary_edges")
    if non_manifold_edges:
        failures.append("non_manifold_edges")
    if inconsistent_edges:
        failures.append("inconsistent_winding")
    if degenerate_faces:
        failures.append("degenerate_faces")
    if duplicate_faces:
        failures.append("duplicate_faces")
    if abs(signed_volume) <= 1e-9:
        failures.append("zero_volume")
    elif signed_volume < 0:
        failures.append("reversed_winding")

    if expected_components is not None and components != expected_components:
        failures.append("component_count_mismatch")

    if expected_dimensions_mm is not None:
        if len(expected_dimensions_mm) != 3:
            raise ValueError("expected_dimensions_mm must contain exactly three values")
        expected_dimensions = [float(value) for value in expected_dimensions_mm]
        if not all(math.isfinite(value) and value >= 0 for value in expected_dimensions):
            failures.append("invalid_expected_dimensions")
        elif "invalid_dimension_tolerance" not in failures and any(
            abs(dimensions[index] - expected_dimensions[index])
            > dimension_tolerance_mm
            for index in range(3)
        ):
            failures.append("dimension_mismatch")

    return {
        "valid": not failures,
        "failures": failures,
        "mesh": {
            "facets": len(triangle_tuple),
            "unique_vertices": len({_round_vertex(vertex) for vertex in all_vertices}),
            "components": components,
            "boundary_edges": boundary_edges,
            "non_manifold_edges": non_manifold_edges,
            "inconsistent_winding_edges": inconsistent_edges,
            "degenerate_faces": degenerate_faces,
            "duplicate_faces": duplicate_faces,
            "signed_volume_mm3": round(signed_volume, 6),
            "volume_mm3": round(abs(signed_volume), 6),
            "minimum_mm": [round(value, 6) for value in minimum],
            "maximum_mm": [round(value, 6) for value in maximum],
            "dimensions_mm": [round(value, 6) for value in dimensions],
        },
    }


def audit_stl(
    path: str | Path,
    expected_components: int | None = None,
    expected_dimensions_mm: list[float] | tuple[float, float, float] | None = None,
    dimension_tolerance_mm: float = 0.2,
) -> dict:
    stl_path = Path(path)
    failures: list[str] = []

    if not stl_path.is_file():
        return {
            "valid": False,
            "path": str(stl_path),
            "failures": ["file_not_found"],
        }
    try:
        file_size = stl_path.stat().st_size
    except OSError:
        return {
            "valid": False,
            "path": str(stl_path),
            "failures": ["file_stat_failed"],
        }
    if file_size > MAX_STL_BYTES:
        return {
            "valid": False,
            "path": str(stl_path),
            "bytes": file_size,
            "failures": ["stl_size_limit_exceeded"],
        }

    try:
        parsed = parse_stl(stl_path)
    except (OSError, ValueError) as error:
        return {
            "valid": False,
            "path": str(stl_path),
            "failures": [str(error)],
        }

    geometry = audit_triangles(
        parsed.triangles,
        expected_components=expected_components,
        expected_dimensions_mm=expected_dimensions_mm,
        dimension_tolerance_mm=dimension_tolerance_mm,
    )
    failures.extend(geometry["failures"])

    return {
        "valid": not failures,
        "path": str(stl_path),
        "sha256": _sha256_file(stl_path),
        "bytes": file_size,
        "format": parsed.format,
        "failures": failures,
        "mesh": geometry["mesh"],
    }


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> None:  # pragma: no cover - CLI wrapper
    parser = argparse.ArgumentParser(
        description="Audit STL topology, connected components, dimensions, and hashes."
    )
    parser.add_argument("stl", type=Path)
    parser.add_argument("--expected-components", type=int)
    parser.add_argument("--expected-dimensions-mm", nargs=3, type=float)
    parser.add_argument("--dimension-tolerance-mm", type=float, default=0.2)
    parser.add_argument("--output", type=Path)
    arguments = parser.parse_args()

    report = audit_stl(
        arguments.stl,
        expected_components=arguments.expected_components,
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
