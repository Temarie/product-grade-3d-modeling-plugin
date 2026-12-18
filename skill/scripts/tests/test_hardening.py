from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import package_release as package_module
import product_release as product_module
import test_product_release as product_fixture
from release_gate import run_release_gate
from test_mesh_audit import cube_triangles, write_binary_stl
from test_support import write_valid_png
from test_validate_3mf import MODEL, write_3mf
from validate_3mf import validate_3mf


class ContractHardeningTests(unittest.TestCase):
    def test_invalid_numeric_contract_returns_structured_failure(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_binary_stl(root / "cube.stl", cube_triangles())
            spec = {
                "schema_version": 1,
                "project_name": "numeric",
                "revision": "R1",
                "units": "millimeter",
                "design_intent": {"manufacturing_process": "CNC"},
                "parts": [
                    {
                        "path": "cube.stl",
                        "expected_dimensions_mm": ["bad", 10, 10],
                    }
                ],
            }
            path = root / "project-spec.json"
            path.write_text(json.dumps(spec), encoding="utf-8")
            report = run_release_gate(root, path)

        self.assertFalse(report["valid"])
        self.assertTrue(
            any("invalid_part_contract_value" in item for item in report["failures"])
        )

    def test_physical_hash_and_measurement_are_enforced(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_binary_stl(root / "cube.stl", cube_triangles())
            evidence = root / "evidence.png"
            write_valid_png(evidence)
            spec = {
                "schema_version": 1,
                "project_name": "physical",
                "revision": "R1",
                "units": "millimeter",
                "design_intent": {
                    "manufacturing_process": "FDM",
                    "material": "PLA",
                    "physical_test_requirements": [
                        {
                            "id": "FIT1",
                            "unit": "millimeter",
                            "minimum": 9,
                            "maximum": 11,
                            "minimum_cycles": 1,
                        }
                    ],
                },
                "critical_dimensions": [
                    {
                        "id": "D1",
                        "nominal_mm": 10,
                        "tolerance_minus_mm": 1,
                        "tolerance_plus_mm": 1,
                    }
                ],
                "parts": [{"path": "cube.stl"}],
                "physical_validation": {
                    "status": "passed",
                    "revision": "R1",
                    "test_coupon": "coupon",
                    "printer": "printer",
                    "material": "PLA",
                    "manufacturing_process": "FDM",
                    "result_notes": "failed range",
                    "tested_at": "2026-06-06T10:00:00Z",
                    "inspector": "QA",
                    "evidence_path": "evidence.png",
                    "evidence_sha256": "0" * 64,
                    "measurements": [
                        {
                            "id": "D1",
                            "actual_mm": 12,
                        }
                    ],
                    "functional_tests": [
                        {
                            "id": "FIT1",
                            "unit": "millimeter",
                            "actual": 10,
                            "cycles": 1,
                        }
                    ],
                },
            }
            path = root / "project-spec.json"
            path.write_text(json.dumps(spec), encoding="utf-8")
            report = run_release_gate(root, path)

        self.assertFalse(report["valid"])
        self.assertIn(
            "physical_validation_evidence_hash_mismatch",
            report["failures"],
        )
        self.assertIn("physical_measurement_out_of_range:0", report["failures"])


class ArchiveHardeningTests(unittest.TestCase):
    def test_suspicious_compression_ratio_stops_before_extraction(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "bomb.zip"
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as package:
                package.writestr("payload.txt", b"0" * 2_000_000)
                package.writestr(
                    "manifest.json",
                    json.dumps(
                        {
                            "schema_version": 1,
                            "project_name": "bomb",
                            "release_status": "DIGITAL_PASS",
                            "units": "millimeter",
                            "files": [],
                        }
                    ),
                )
            with patch.object(package_module, "MAX_COMPRESSION_RATIO", 2):
                report = package_module.validate_release(archive)

        self.assertFalse(report["valid"])
        self.assertTrue(
            any(
                item.startswith("suspicious_compression_ratio:")
                for item in report["failures"]
            )
        )

    def test_archive_symlink_is_rejected_without_touching_target(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input"
            source.mkdir()
            write_binary_stl(source / "cube.stl", cube_triangles())
            target = root / "existing.zip"
            target.write_bytes(b"keep")
            link = root / "release.zip"
            link.symlink_to(target)
            report = package_module.build_release(source, link, "product")

            self.assertEqual(target.read_bytes(), b"keep")
        self.assertFalse(report["valid"])
        self.assertIn("archive_symlink_forbidden", report["failures"])


class ThreeMfHardeningTests(unittest.TestCase):
    def test_build_transform_changes_contract_dimensions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scaled.3mf"
            transformed = MODEL.replace(
                '<item objectid="1"/>',
                '<item objectid="1" transform="2 0 0 0 2 0 0 0 2 0 0 0"/>',
            )
            write_3mf(path, transformed)
            report = validate_3mf(
                path,
                expected_dimensions_mm=[10, 10, 10],
                dimension_tolerance_mm=0.1,
            )

        self.assertFalse(report["valid"])
        self.assertEqual(report["model"]["dimensions_mm"], [20.0, 20.0, 20.0])
        self.assertIn("dimension_mismatch", report["failures"])

    def test_unknown_material_resource_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "resource.3mf"
            model = MODEL.replace(
                '<object id="1" type="model">',
                '<object id="1" type="model" pid="999">',
            )
            write_3mf(path, model)
            report = validate_3mf(path)

        self.assertFalse(report["valid"])
        self.assertIn(
            "object_references_unknown_resource:object=1:pid=999",
            report["failures"],
        )


class ProductReleaseHardeningTests(unittest.TestCase):
    @patch.object(product_module, "independent_open_check")
    def test_additive_release_without_slice_job_is_blocked(
        self,
        independent_open,
    ) -> None:
        independent_open.return_value = {
            "valid": True,
            "failures": [],
            "successful_readers": 2,
        }
        fixture = product_fixture.ProductReleaseTests()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            spec, spec_path = fixture._valid_project(root)
            spec["design_intent"]["manufacturing_process"] = "FDM"
            spec_path.write_text(json.dumps(spec), encoding="utf-8")
            report = product_module.release_product(
                root,
                spec_path,
                root.parent / "blocked.zip",
                2,
            )

        self.assertFalse(report["valid"])
        self.assertIn(
            "slice_jobs_missing_for_additive_process",
            report["failures"],
        )

    @patch.object(product_module, "_run_complete_pass")
    def test_inconsistent_complete_passes_are_blocked(self, run_pass) -> None:
        run_pass.side_effect = [
            {"valid": True, "failures": [], "gate": {"status": "AUTOMATED_CONTRACT_PASS"}},
            {
                "valid": True,
                "failures": [],
                "gate": {"status": "AUTOMATED_CONTRACT_PASS"},
                "manual_reviews": [{"revision": "changed"}],
            },
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            spec = {
                "schema_version": 1,
                "project_name": "unstable",
                "revision": "R1",
                "units": "millimeter",
                "design_intent": {"manufacturing_process": "CNC"},
                "parts": [{"path": "missing.stl"}],
            }
            spec_path = root / "spec.json"
            spec_path.write_text(json.dumps(spec), encoding="utf-8")
            report = product_module.release_product(
                root,
                spec_path,
                root.parent / "unstable.zip",
                2,
            )

        self.assertFalse(report["valid"])
        self.assertIn("consecutive_complete_passes_differ", report["failures"])


if __name__ == "__main__":
    unittest.main()
