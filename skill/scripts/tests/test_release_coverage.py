from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import package_release
import product_release
from test_mesh_audit import cube_triangles, write_binary_stl


class ReleaseCoverageTests(unittest.TestCase):
    def test_product_contract_failure_matrix(self) -> None:
        failures = product_release._product_contract_failures(
            {
                "design_intent": {
                    "product_summary": "",
                    "primary_user": 7,
                    "manufacturing_process": "",
                    "material": "",
                    "appearance_requirements": [],
                    "functional_requirements": "bad",
                    "physical_test_requirements": [],
                },
                "evidence": [
                    "bad",
                    {"id": ""},
                    {
                        "id": "E1",
                        "type": "",
                        "source": "",
                        "claim": "",
                        "confidence": "",
                    },
                    {
                        "id": "E1",
                        "type": "measured",
                        "source": "tool",
                        "claim": "claim",
                        "confidence": "high",
                    },
                ],
                "critical_dimensions": [
                    "bad",
                    {"id": ""},
                    {
                        "id": "D1",
                        "description": "",
                        "verification_method": "",
                        "nominal_mm": "bad",
                        "evidence_ids": ["missing"],
                    },
                    {
                        "id": "D1",
                        "description": "duplicate",
                        "verification_method": "caliper",
                        "nominal_mm": 1,
                        "tolerance_plus_mm": 0.1,
                        "tolerance_minus_mm": 0.1,
                        "evidence_ids": ["E1"],
                    },
                ],
                "interfaces": ["bad", {"id": "I1"}],
                "assembly": {"applicable": False},
                "parts": [
                    "bad",
                    {
                        "path": "part.stl",
                        "role": "",
                        "expected_dimensions_mm": "bad",
                        "expected_components": 0,
                    },
                ],
            }
        )
        self.assertIn("design_intent_field_missing:product_summary", failures)
        self.assertIn("evidence_id_duplicate:E1", failures)
        self.assertIn("critical_dimension_id_duplicate:D1", failures)
        self.assertIn("interface_field_missing:I1:description", failures)
        self.assertIn("assembly_not_applicable_rationale_missing", failures)
        self.assertIn("part_component_contract_missing:part.stl", failures)

    def test_package_and_extract_preconditions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            missing = package_release.build_release(
                root / "missing",
                root / "out.zip",
                "missing",
            )
            self.assertIn("input_directory_not_found", missing["failures"])

            source = root / "delivery"
            source.mkdir()
            write_binary_stl(source / "part.stl", cube_triangles())
            inside = package_release.build_release(
                source,
                source / "out.zip",
                "inside",
            )
            self.assertIn("archive_inside_input_tree_forbidden", inside["failures"])

            unsigned = package_release.build_release(
                source,
                root / "unsigned.zip",
                "unsigned",
            )
            self.assertIn("release_signing_key_required", unsigned["failures"])
            self.assertIn("trusted_public_key_required", unsigned["failures"])

            destination = root / "not-empty"
            destination.mkdir()
            (destination / "keep.txt").write_text("keep", encoding="utf-8")
            extraction = package_release.extract_release(
                root / "missing.zip",
                destination,
                root / "missing-public.pem",
            )
            self.assertIn("destination_must_be_empty", extraction["failures"])


if __name__ == "__main__":
    unittest.main()
