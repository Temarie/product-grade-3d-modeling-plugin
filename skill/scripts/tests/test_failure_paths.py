from __future__ import annotations

import json
import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path

from mesh_audit import audit_stl
from package_release import build_release, validate_release
from release_gate import run_release_gate
from test_mesh_audit import cube_triangles
from test_support import generate_test_keys, sign_payload, write_valid_png
from test_validate_3mf import MODEL, write_3mf
from validate_3mf import validate_3mf


def write_ascii_stl(path: Path) -> None:
    lines = ["solid cube"]
    for triangle in cube_triangles():
        lines.extend(
            [
                "facet normal 0 0 0",
                "outer loop",
                *(f"vertex {x} {y} {z}" for x, y, z in triangle),
                "endloop",
                "endfacet",
            ]
        )
    lines.append("endsolid cube")
    path.write_text("\n".join(lines), encoding="utf-8")


class MeshFailurePathTests(unittest.TestCase):
    def test_missing_and_invalid_ascii_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            missing = audit_stl(root / "missing.stl")
            invalid_path = root / "invalid.stl"
            invalid_path.write_text("solid empty\nendsolid", encoding="utf-8")
            invalid = audit_stl(invalid_path)

        self.assertIn("file_not_found", missing["failures"])
        self.assertIn("invalid_ascii_stl_triangle_count", invalid["failures"])

    def test_ascii_cube_is_supported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cube.stl"
            write_ascii_stl(path)
            report = audit_stl(path)
        self.assertTrue(report["valid"])
        self.assertEqual(report["format"], "ascii")

    def test_invalid_dimension_contract_raises(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cube.stl"
            write_ascii_stl(path)
            with self.assertRaises(ValueError):
                audit_stl(path, expected_dimensions_mm=[10.0, 10.0])


class PackageFailurePathTests(unittest.TestCase):
    def test_missing_input_and_empty_input_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            missing = build_release(root / "missing", root / "missing.zip", "missing")
            empty = root / "empty"
            empty.mkdir()
            empty_report = build_release(empty, root / "empty.zip", "empty")

        self.assertIn("input_directory_not_found", missing["failures"])
        self.assertIn("empty_release", empty_report["failures"])

    def test_unsupported_and_non_ascii_names_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            source.mkdir()
            (source / "模型.exe").write_bytes(b"not allowed")
            report = build_release(source, root / "release.zip", "unsafe")

        self.assertFalse(report["valid"])
        self.assertTrue(
            any(item.startswith("non_ascii_delivery_name") for item in report["failures"])
        )
        self.assertTrue(
            any(
                item.startswith("unsupported_delivery_extension")
                for item in report["failures"]
            )
        )

    def test_invalid_zip_and_missing_manifest_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            invalid = root / "invalid.zip"
            invalid.write_bytes(b"not zip")
            invalid_report = validate_release(invalid)
            no_manifest = root / "no-manifest.zip"
            with zipfile.ZipFile(no_manifest, "w") as package:
                package.writestr("part.txt", "data")
            missing_report = validate_release(no_manifest)

        self.assertIn("invalid_zip", invalid_report["failures"])
        self.assertIn("manifest_missing", missing_report["failures"])


class ReleaseGateFailurePathTests(unittest.TestCase):
    def test_invalid_spec_and_missing_required_file_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            invalid = root / "invalid.json"
            invalid.write_text("{", encoding="utf-8")
            invalid_report = run_release_gate(root, invalid)
            spec = root / "spec.json"
            spec.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "project_name": "missing-file",
                        "units": "millimeter",
                        "required_files": ["notes.txt"],
                        "parts": [{"path": "missing.stl"}],
                    }
                ),
                encoding="utf-8",
            )
            missing_report = run_release_gate(root, spec)

        self.assertIn("project_spec_invalid_json", invalid_report["failures"])
        self.assertIn("required_file_missing:notes.txt", missing_report["failures"])
        self.assertIn("part_missing:missing.stl", missing_report["failures"])

    def test_fake_physical_status_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "cube.stl"
            write_ascii_stl(path)
            spec = root / "spec.json"
            spec.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "project_name": "physical",
                        "revision": "R1",
                        "units": "millimeter",
                        "design_intent": {"manufacturing_process": "CNC"},
                        "parts": [{"path": "cube.stl"}],
                        "physical_validation": {"status": "passed"},
                    }
                ),
                encoding="utf-8",
            )
            report = run_release_gate(root, spec)

        self.assertFalse(report["valid"])
        self.assertIn(
            "physical_validation_field_missing:evidence_path",
            report["failures"],
        )

    def test_complete_physical_evidence_is_validated(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_ascii_stl(root / "cube.stl")
            evidence = root / "validation" / "coupon-photo.png"
            evidence.parent.mkdir()
            write_valid_png(evidence)
            spec = {
                "schema_version": 1,
                "project_name": "physical",
                "revision": "R2",
                "units": "millimeter",
                "design_intent": {
                    "manufacturing_process": "FDM",
                    "material": "PLA",
                    "physical_test_requirements": [
                        {
                            "id": "FIT-001",
                            "unit": "millimeter",
                            "minimum": 9.8,
                            "maximum": 10.2,
                            "minimum_cycles": 1,
                        }
                    ],
                },
                "critical_dimensions": [
                    {
                        "id": "D-001",
                        "nominal_mm": 10.0,
                        "tolerance_minus_mm": 0.2,
                        "tolerance_plus_mm": 0.2,
                    }
                ],
                "parts": [{"path": "cube.stl"}],
                "physical_validation": {
                    "status": "passed",
                    "revision": "R2",
                    "test_coupon": "coupon-01",
                    "printer": "printer-01",
                    "material": "PLA",
                    "manufacturing_process": "FDM",
                    "result_notes": "Fit accepted.",
                    "tested_at": "2026-06-06T10:00:00+08:00",
                    "inspector": "QA",
                    "evidence_path": "validation/coupon-photo.png",
                    "evidence_sha256": hashlib.sha256(
                        evidence.read_bytes()
                    ).hexdigest(),
                    "measurements": [
                        {
                            "id": "D-001",
                            "actual_mm": 10.02,
                        }
                    ],
                    "functional_tests": [
                        {
                            "id": "FIT-001",
                            "unit": "millimeter",
                            "actual": 10.02,
                            "cycles": 1,
                        }
                    ],
                },
            }
            private_key, public_key = generate_test_keys(root)
            attestation = root / "validation" / "physical-attestation.json"
            signature = root / "validation" / "physical-attestation.sig"
            physical = spec["physical_validation"]
            attestation.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "project_name": spec["project_name"],
                        "revision": spec["revision"],
                        "inspector": physical["inspector"],
                        "material": physical["material"],
                        "manufacturing_process": physical["manufacturing_process"],
                        "evidence_sha256": physical["evidence_sha256"],
                        "measurements": physical["measurements"],
                        "functional_tests": physical["functional_tests"],
                        "tested_at": physical["tested_at"],
                    }
                ),
                encoding="utf-8",
            )
            sign_payload(attestation, private_key, signature)
            physical["attestation_path"] = "validation/physical-attestation.json"
            physical["attestation_signature_path"] = "validation/physical-attestation.sig"
            spec_path = root / "spec.json"
            spec_path.write_text(json.dumps(spec), encoding="utf-8")
            report = run_release_gate(
                root,
                spec_path,
                trusted_physical_public_key=public_key,
            )

        self.assertTrue(report["valid"])
        self.assertEqual(report["status"], "PHYSICAL_EVIDENCE_PASS")


class ThreeMfFailurePathTests(unittest.TestCase):
    def test_invalid_zip_and_dimension_mismatch_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            invalid = root / "invalid.3mf"
            invalid.write_bytes(b"not zip")
            invalid_report = validate_3mf(invalid)
            model = root / "part.3mf"
            write_3mf(model)
            dimension_report = validate_3mf(
                model,
                expected_dimensions_mm=[10.0, 10.0, 12.0],
                dimension_tolerance_mm=0.1,
            )

        self.assertIn("invalid_zip_container", invalid_report["failures"])
        self.assertIn("dimension_mismatch", dimension_report["failures"])

    def test_unknown_build_object_and_wrong_unit_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.3mf"
            model = MODEL.replace('unit="millimeter"', 'unit="inch"').replace(
                'objectid="1"',
                'objectid="99"',
            )
            write_3mf(path, model)
            report = validate_3mf(path)

        self.assertIn("unit_not_millimeter:inch", report["failures"])
        self.assertIn("build_references_unknown_object:99", report["failures"])


if __name__ == "__main__":
    unittest.main()
