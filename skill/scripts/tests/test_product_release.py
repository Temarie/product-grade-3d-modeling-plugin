from __future__ import annotations

import json
import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from product_release import release_product
from test_mesh_audit import cube_triangles, write_binary_stl
from test_support import generate_test_keys, write_valid_pdf, write_valid_png


class ProductReleaseTests(unittest.TestCase):
    REVIEW_CHECKS = {
        "requirements": {
            "evidence_resolved": True,
            "units_confirmed": True,
            "critical_dimensions_confirmed": True,
            "interfaces_confirmed": True,
        },
        "master_model": {
            "editable_source_opened": True,
            "source_rebuilt": True,
            "export_scope_confirmed": True,
        },
        "assembly": {
            "sequence_complete": True,
            "insertion_paths_checked": True,
            "service_access_checked": True,
        },
        "dfm": {
            "process_constraints_checked": True,
            "minimum_features_checked": True,
            "manufacturing_orientation_checked": True,
        },
        "drawings": {
            "dimensions_present": True,
            "tolerances_present": True,
            "revision_present": True,
            "material_finish_present": True,
        },
        "visual": {
            "orthographic_views_present": True,
            "reference_comparison_complete": True,
            "openings_and_seams_checked": True,
        },
    }

    def _write_evidence(
        self,
        delivery: Path,
        spec: dict,
        gate: str,
        artifact: str,
    ) -> str:
        path = delivery / "validation" / f"{gate}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        artifact_path = delivery / artifact
        payload = {
            "schema_version": 1,
            "project_name": spec["project_name"],
            "revision": spec["revision"],
            "gate": gate,
            "status": "passed",
            "reviewer": "independent-reviewer",
            "reviewed_at": "2026-06-06T10:00:00+08:00",
            "artifacts": [
                {
                    "path": artifact,
                    "sha256": hashlib.sha256(
                        artifact_path.read_bytes()
                    ).hexdigest(),
                }
            ],
            "checks": self.REVIEW_CHECKS[gate],
            "findings": [],
        }
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path.relative_to(delivery).as_posix()

    def _valid_project(self, delivery: Path) -> tuple[dict, Path]:
        (delivery / "stl").mkdir(parents=True)
        write_binary_stl(delivery / "stl" / "cube.stl", cube_triangles())
        (delivery / "source").mkdir()
        (delivery / "source" / "cube.scad").write_text(
            "cube([10,10,10]);\n",
            encoding="utf-8",
        )
        (delivery / "PRINT_NOTES.txt").write_text(
            "Units: millimeters\n",
            encoding="utf-8",
        )
        (delivery / "drawings").mkdir()
        write_valid_pdf(delivery / "drawings" / "assembly.pdf")
        write_valid_pdf(delivery / "drawings" / "part.pdf")
        (delivery / "preview").mkdir()
        write_valid_png(delivery / "preview" / "isometric.png")
        (delivery / "validation").mkdir(exist_ok=True)
        (delivery / "docs").mkdir()
        (delivery / "docs" / "dfm.json").write_text(
            '{"status":"reviewed"}',
            encoding="utf-8",
        )
        spec = {
            "schema_version": 1,
            "project_name": "cube-product",
            "revision": "R1",
            "units": "millimeter",
            "design_intent": {
                "product_summary": "A dimensionally controlled cube fixture.",
                "primary_user": "Manufacturing technician",
                "manufacturing_process": "CNC",
                "material": "6061 aluminum",
                "appearance_requirements": ["Uniform deburred finish"],
                "functional_requirements": ["Remain a closed solid"],
                "physical_test_requirements": [
                    {
                        "id": "FIT1",
                        "unit": "millimeter",
                        "minimum": 9.8,
                        "maximum": 10.2,
                        "minimum_cycles": 1,
                    }
                ],
            },
            "evidence": [
                {
                    "id": "E1",
                    "type": "measured",
                    "source": "caliper",
                    "claim": "Target envelope is 10 mm.",
                    "confidence": "high",
                }
            ],
            "critical_dimensions": [
                {
                    "id": "D1",
                    "description": "Cube width",
                    "nominal_mm": 10.0,
                    "tolerance_plus_mm": 0.2,
                    "tolerance_minus_mm": 0.2,
                    "verification_method": "caliper",
                    "evidence_ids": ["E1"],
                }
            ],
            "interfaces": [
                {
                    "id": "I1",
                    "description": "Fixture mounting face",
                    "assembly_direction": "+Z",
                    "service_access": "Unobstructed from top",
                }
            ],
            "assembly": {
                "applicable": True,
                "sequence": ["Place the cube on the fixture."],
            },
            "required_files": ["PRINT_NOTES.txt"],
            "parts": [
                {
                    "path": "stl/cube.stl",
                    "role": "manufactured_part",
                    "expected_components": 1,
                    "expected_dimensions_mm": [10.0, 10.0, 10.0],
                    "minimum_independent_readers": 2,
                }
            ],
            "digital_validation": {
                "reviews": {},
                "source_rebuilds": [],
                "slice_jobs": [],
            },
        }
        review_artifacts = {
            "requirements": "PRINT_NOTES.txt",
            "master_model": "source/cube.scad",
            "assembly": "drawings/assembly.pdf",
            "dfm": "docs/dfm.json",
            "drawings": "drawings/part.pdf",
            "visual": "preview/isometric.png",
        }
        for gate, artifact in review_artifacts.items():
            spec["digital_validation"]["reviews"][gate] = self._write_evidence(
                delivery,
                spec,
                gate,
                artifact,
            )
        spec["digital_validation"]["source_rebuilds"].append(
            {
                "mode": "openscad",
                "source": "source/cube.scad",
                "released_output": "stl/cube.stl",
            }
        )
        spec_path = delivery / "project-spec.json"
        spec_path.write_text(json.dumps(spec), encoding="utf-8")
        return spec, spec_path

    @patch("product_release.export_openscad")
    @patch("product_release.independent_open_check")
    def test_two_pass_release_builds_reopenable_archive(
        self,
        independent_open_check,
        export_openscad,
    ) -> None:
        independent_open_check.return_value = {
            "valid": True,
            "failures": [],
            "successful_readers": 2,
            "readers": [{"name": "reader-a"}, {"name": "reader-b"}],
        }

        def rebuild(_source, output, definitions):
            write_binary_stl(Path(output), cube_triangles())
            return {"valid": True, "failures": [], "definitions": definitions}

        export_openscad.side_effect = rebuild
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            delivery = root / "delivery"
            _spec, spec_path = self._valid_project(delivery)
            archive = root / "cube-product.zip"
            private_key, public_key = generate_test_keys(root)

            report = release_product(
                delivery,
                spec_path,
                archive,
                consecutive_passes=2,
                signing_private_key=private_key,
                trusted_public_key=public_key,
            )

            self.assertTrue(report["valid"])
            self.assertEqual(report["status"], "DIGITAL_PASS")
            self.assertTrue(archive.is_file())
            with zipfile.ZipFile(archive) as package:
                self.assertIn(
                    "validation/product-release-report.json",
                    package.namelist(),
                )
                embedded = json.loads(
                    package.read("validation/product-release-report.json")
                )
            self.assertEqual(embedded["status"], "DIGITAL_PASS")

    @patch("product_release.export_openscad")
    @patch("product_release.independent_open_check")
    def test_fewer_than_two_passes_is_blocked(
        self,
        independent_open_check,
        export_openscad,
    ) -> None:
        independent_open_check.return_value = {
            "valid": True,
            "failures": [],
            "successful_readers": 2,
        }

        def rebuild(_source, output, definitions):
            write_binary_stl(Path(output), cube_triangles())
            return {"valid": True, "failures": [], "definitions": definitions}

        export_openscad.side_effect = rebuild
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _spec, spec_path = self._valid_project(root)
            private_key, public_key = generate_test_keys(root)

            report = release_product(
                root,
                spec_path,
                root.parent / "blocked.zip",
                consecutive_passes=1,
                signing_private_key=private_key,
                trusted_public_key=public_key,
            )

            self.assertFalse(report["valid"])
            self.assertIn(
                "consecutive_passes_must_be_at_least_two",
                report["failures"],
            )


if __name__ == "__main__":
    unittest.main()
