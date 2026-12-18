from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from package_release import build_release, validate_release
from test_mesh_audit import cube_triangles, write_binary_stl
from test_support import generate_test_keys


class ReleasePackageTests(unittest.TestCase):
    def test_release_round_trip_passes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            input_directory = root / "input"
            input_directory.mkdir()
            write_binary_stl(input_directory / "part.stl", cube_triangles())
            (input_directory / "PRINT_NOTES.txt").write_text(
                "Units: millimeters\nMaterial: PLA\n",
                encoding="utf-8",
            )
            archive = root / "release.zip"
            private_key, public_key = generate_test_keys(root)

            build_report = build_release(
                input_directory=input_directory,
                archive_path=archive,
                project_name="test-product",
                signing_private_key=private_key,
                trusted_public_key=public_key,
            )
            validation_report = validate_release(
                archive,
                trusted_public_key=public_key,
            )

            self.assertTrue(build_report["valid"])
            self.assertTrue(validation_report["valid"])
            self.assertTrue(archive.exists())

            with zipfile.ZipFile(archive) as package:
                manifest = json.loads(package.read("manifest.json"))
            self.assertEqual(manifest["project_name"], "test-product")
            self.assertEqual(manifest["units"], "millimeter")
            self.assertEqual(len(manifest["files"]), 2)
            self.assertIn("manifest.sig", package.namelist())

    def test_tampered_archive_fails_hash_validation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            input_directory = root / "input"
            input_directory.mkdir()
            write_binary_stl(input_directory / "part.stl", cube_triangles())
            archive = root / "release.zip"
            private_key, public_key = generate_test_keys(root)
            build_release(
                input_directory,
                archive,
                "test-product",
                signing_private_key=private_key,
                trusted_public_key=public_key,
            )

            tampered = root / "tampered.zip"
            with zipfile.ZipFile(archive) as source, zipfile.ZipFile(
                tampered, "w", zipfile.ZIP_DEFLATED
            ) as target:
                for name in source.namelist():
                    payload = source.read(name)
                    if name == "part.stl":
                        payload += b"tampered"
                    target.writestr(name, payload)

            report = validate_release(
                tampered,
                trusted_public_key=public_key,
            )

            self.assertFalse(report["valid"])
            self.assertIn("hash_mismatch:part.stl", report["failures"])

    def test_archive_with_path_traversal_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "unsafe.zip"
            with zipfile.ZipFile(archive, "w") as package:
                package.writestr("../escape.stl", b"unsafe")
                package.writestr(
                    "manifest.json",
                    json.dumps(
                        {
                            "schema_version": 1,
                            "project_name": "unsafe",
                            "units": "millimeter",
                            "files": [],
                        }
                    ),
                )

            report = validate_release(archive)

            self.assertFalse(report["valid"])
            self.assertIn("unsafe_archive_path:../escape.stl", report["failures"])

    def test_failed_rebuild_removes_existing_archive(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input"
            source.mkdir()
            (source / "bad.exe").write_bytes(b"blocked")
            archive = root / "release.zip"
            archive.write_bytes(b"existing archive")

            report = build_release(source, archive, "product")

            self.assertFalse(report["valid"])
            self.assertFalse(archive.exists())

    def test_invalid_manifest_contract_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "invalid-manifest.zip"
            with zipfile.ZipFile(archive, "w") as package:
                package.writestr("part.stl", b"data")
                package.writestr(
                    "manifest.json",
                    json.dumps(
                        {
                            "schema_version": 99,
                            "project_name": "",
                            "release_status": "PRETEND_PASS",
                            "units": "inch",
                            "files": [
                                {
                                    "path": "part.stl",
                                    "bytes": -1,
                                    "sha256": "bad",
                                }
                            ],
                        }
                    ),
                )

            report = validate_release(archive)

            self.assertFalse(report["valid"])
            self.assertIn("manifest_schema_version_invalid", report["failures"])
            self.assertIn("manifest_units_invalid", report["failures"])
            self.assertIn("manifest_release_status_invalid", report["failures"])

    def test_direct_digital_pass_requires_product_gate_report(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input"
            source.mkdir()
            write_binary_stl(source / "part.stl", cube_triangles())
            private_key, public_key = generate_test_keys(root)
            report = build_release(
                source,
                root / "release.zip",
                "ungated",
                release_status="DIGITAL_PASS",
                signing_private_key=private_key,
                trusted_public_key=public_key,
            )
        self.assertFalse(report["valid"])
        self.assertIn("product_release_report_required", report["failures"])

    def test_archive_parent_symlink_is_rejected_without_deleting_target(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input"
            source.mkdir()
            write_binary_stl(source / "part.stl", cube_triangles())
            outside = root / "outside"
            outside.mkdir()
            target = outside / "release.zip"
            target.write_bytes(b"keep")
            link = root / "linked-output"
            link.symlink_to(outside, target_is_directory=True)
            report = build_release(source, link / "release.zip", "unsafe")
            self.assertFalse(report["valid"])
            self.assertIn("archive_symlink_forbidden", report["failures"])
            self.assertEqual(target.read_bytes(), b"keep")


if __name__ == "__main__":
    unittest.main()
