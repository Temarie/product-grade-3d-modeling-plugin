from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

from mesh_audit import audit_stl


Triangle = tuple[
    tuple[float, float, float],
    tuple[float, float, float],
    tuple[float, float, float],
]


def cube_triangles(origin=(0.0, 0.0, 0.0), size=10.0) -> list[Triangle]:
    x, y, z = origin
    vertices = [
        (x, y, z),
        (x + size, y, z),
        (x + size, y + size, z),
        (x, y + size, z),
        (x, y, z + size),
        (x + size, y, z + size),
        (x + size, y + size, z + size),
        (x, y + size, z + size),
    ]
    faces = [
        (0, 2, 1),
        (0, 3, 2),
        (4, 5, 6),
        (4, 6, 7),
        (0, 1, 5),
        (0, 5, 4),
        (1, 2, 6),
        (1, 6, 5),
        (2, 3, 7),
        (2, 7, 6),
        (3, 0, 4),
        (3, 4, 7),
    ]
    return [tuple(vertices[index] for index in face) for face in faces]


def write_binary_stl(path: Path, triangles: list[Triangle]) -> None:
    payload = bytearray(b"test fixture".ljust(80, b"\0"))
    payload.extend(struct.pack("<I", len(triangles)))
    for triangle in triangles:
        payload.extend(struct.pack("<3f", 0.0, 0.0, 0.0))
        for vertex in triangle:
            payload.extend(struct.pack("<3f", *vertex))
        payload.extend(struct.pack("<H", 0))
    path.write_bytes(payload)


class MeshAuditTests(unittest.TestCase):
    def test_valid_cube_passes_topology_checks(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cube.stl"
            write_binary_stl(path, cube_triangles())

            report = audit_stl(path)

            self.assertTrue(report["valid"])
            self.assertEqual(report["mesh"]["components"], 1)
            self.assertEqual(report["mesh"]["boundary_edges"], 0)
            self.assertEqual(report["mesh"]["non_manifold_edges"], 0)
            self.assertEqual(report["mesh"]["degenerate_faces"], 0)
            self.assertEqual(report["mesh"]["duplicate_faces"], 0)
            self.assertEqual(report["mesh"]["dimensions_mm"], [10.0, 10.0, 10.0])

    def test_missing_face_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "open_cube.stl"
            write_binary_stl(path, cube_triangles()[:-1])

            report = audit_stl(path)

            self.assertFalse(report["valid"])
            self.assertGreater(report["mesh"]["boundary_edges"], 0)

    def test_duplicate_face_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "duplicate.stl"
            triangles = cube_triangles()
            write_binary_stl(path, triangles + [triangles[0]])

            report = audit_stl(path)

            self.assertFalse(report["valid"])
            self.assertEqual(report["mesh"]["duplicate_faces"], 1)

    def test_unexpected_multiple_components_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "two_cubes.stl"
            triangles = cube_triangles() + cube_triangles((20.0, 0.0, 0.0))
            write_binary_stl(path, triangles)

            report = audit_stl(path, expected_components=1)

            self.assertFalse(report["valid"])
            self.assertEqual(report["mesh"]["components"], 2)
            self.assertIn("component_count_mismatch", report["failures"])

    def test_dimension_contract_is_enforced(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cube.stl"
            write_binary_stl(path, cube_triangles())

            report = audit_stl(
                path,
                expected_dimensions_mm=[10.0, 10.0, 12.0],
                dimension_tolerance_mm=0.1,
            )

            self.assertFalse(report["valid"])
            self.assertIn("dimension_mismatch", report["failures"])

    def test_reversed_winding_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "inside-out.stl"
            reversed_faces = [
                (triangle[0], triangle[2], triangle[1])
                for triangle in cube_triangles()
            ]
            write_binary_stl(path, reversed_faces)
            report = audit_stl(path)

        self.assertFalse(report["valid"])
        self.assertIn("reversed_winding", report["failures"])


if __name__ == "__main__":
    unittest.main()
