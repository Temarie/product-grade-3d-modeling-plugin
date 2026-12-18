from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from release_gate import run_release_gate
from test_mesh_audit import cube_triangles, write_binary_stl


class ReleaseGateTests(unittest.TestCase):
    def test_valid_project_reaches_digital_pass_only(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "stl").mkdir()
            write_binary_stl(root / "stl" / "cube.stl", cube_triangles())
            (root / "PRINT_NOTES.txt").write_text("Units: millimeters\n")
            spec = {
                "schema_version": 1,
                "project_name": "cube-product",
                "revision": "R1",
                "units": "millimeter",
                "design_intent": {"manufacturing_process": "CNC"},
                "required_files": ["PRINT_NOTES.txt"],
                "parts": [
                    {
                        "path": "stl/cube.stl",
                        "expected_components": 1,
                        "expected_dimensions_mm": [10.0, 10.0, 10.0],
                        "dimension_tolerance_mm": 0.1,
                    }
                ],
                "physical_validation": {"status": "not_run"},
            }
            spec_path = root / "project-spec.json"
            spec_path.write_text(json.dumps(spec), encoding="utf-8")

            report = run_release_gate(root, spec_path)

            self.assertTrue(report["valid"])
            self.assertEqual(report["status"], "AUTOMATED_CONTRACT_PASS")
            self.assertEqual(report["physical_validation"], "NOT_VALIDATED")

    def test_dimension_failure_blocks_release(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_binary_stl(root / "cube.stl", cube_triangles())
            spec = {
                "schema_version": 1,
                "project_name": "bad-size",
                "revision": "R1",
                "units": "millimeter",
                "design_intent": {"manufacturing_process": "CNC"},
                "parts": [
                    {
                        "path": "cube.stl",
                        "expected_dimensions_mm": [10.0, 10.0, 12.0],
                        "dimension_tolerance_mm": 0.1,
                    }
                ],
            }
            spec_path = root / "project-spec.json"
            spec_path.write_text(json.dumps(spec), encoding="utf-8")

            report = run_release_gate(root, spec_path)

            self.assertFalse(report["valid"])
            self.assertEqual(report["status"], "BLOCKED")
            self.assertIn("part_invalid:cube.stl:dimension_mismatch", report["failures"])

    def test_path_escape_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            spec = {
                "schema_version": 1,
                "project_name": "unsafe",
                "revision": "R1",
                "units": "millimeter",
                "design_intent": {"manufacturing_process": "CNC"},
                "parts": [{"path": "../outside.stl"}],
            }
            spec_path = root / "project-spec.json"
            spec_path.write_text(json.dumps(spec), encoding="utf-8")

            report = run_release_gate(root, spec_path)

            self.assertFalse(report["valid"])
            self.assertIn("unsafe_project_path:../outside.stl", report["failures"])


if __name__ == "__main__":
    unittest.main()
