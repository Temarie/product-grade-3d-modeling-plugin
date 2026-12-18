from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import package_release as package_module
import validate_3mf as three_mf_module
from package_release import build_release, validate_release
from test_mesh_audit import cube_triangles, write_binary_stl
from test_support import generate_test_keys
from test_validate_3mf import write_3mf
from validate_3mf import validate_3mf


class SecurityRegressionTests(unittest.TestCase):
    def test_fake_image_blocks_release(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            delivery = root / "delivery"
            delivery.mkdir()
            write_binary_stl(delivery / "part.stl", cube_triangles())
            (delivery / "preview.png").write_bytes(b"not-a-png")
            private_key, public_key = generate_test_keys(root)

            report = build_release(
                delivery,
                root / "release.zip",
                "fake-image",
                signing_private_key=private_key,
                trusted_public_key=public_key,
            )

        self.assertFalse(report["valid"])
        self.assertIn(
            "invalid_artifact:preview.png:png_signature_invalid",
            report["failures"],
        )

    def test_text_only_release_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            delivery = root / "delivery"
            delivery.mkdir()
            (delivery / "notes.txt").write_text(
                "This archive contains no release geometry.",
                encoding="utf-8",
            )
            private_key, public_key = generate_test_keys(root)
            report = build_release(
                delivery,
                root / "release.zip",
                "text-only",
                signing_private_key=private_key,
                trusted_public_key=public_key,
            )

        self.assertFalse(report["valid"])
        self.assertIn("release_geometry_missing", report["failures"])

    def test_rehashed_tamper_fails_signature(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            delivery = root / "delivery"
            delivery.mkdir()
            write_binary_stl(delivery / "part.stl", cube_triangles())
            private_key, public_key = generate_test_keys(root)
            archive = root / "release.zip"
            build_release(
                delivery,
                archive,
                "signed",
                signing_private_key=private_key,
                trusted_public_key=public_key,
            )
            tampered = root / "tampered.zip"
            with zipfile.ZipFile(archive) as source:
                manifest = json.loads(source.read("manifest.json"))
                manifest["project_name"] = "attacker-rehashed"
                with zipfile.ZipFile(tampered, "w", zipfile.ZIP_DEFLATED) as target:
                    for name in source.namelist():
                        if name == "manifest.json":
                            target.writestr(
                                name,
                                json.dumps(manifest, indent=2) + "\n",
                            )
                        else:
                            target.writestr(name, source.read(name))

            report = validate_release(
                tampered,
                trusted_public_key=public_key,
            )

        self.assertFalse(report["valid"])
        self.assertIn("openssl_operation_failed", report["failures"])

    def test_utf16_dtd_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "entity.3mf"
            xml = (
                '<?xml version="1.0" encoding="UTF-16"?>'
                '<!DOCTYPE model [<!ENTITY x "expanded">]>'
                '<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
                'unit="millimeter"><resources/><build/></model>'
            ).encode("utf-16")
            with zipfile.ZipFile(path, "w") as package:
                package.writestr("3D/3dmodel.model", xml)

            report = validate_3mf(path)

        self.assertFalse(report["valid"])
        self.assertTrue(
            any("xml_dtd_or_entity_forbidden" in value for value in report["failures"])
        )

    def test_input_size_limit_runs_before_hashing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            delivery = root / "delivery"
            delivery.mkdir()
            payload = delivery / "part.stl"
            payload.write_bytes(b"0" * 64)
            original_limit = package_module.MAX_INPUT_FILE_BYTES
            package_module.MAX_INPUT_FILE_BYTES = 32
            try:
                files, failures = package_module._scan_input_directory(delivery)
            finally:
                package_module.MAX_INPUT_FILE_BYTES = original_limit

        self.assertEqual(files, [])
        self.assertIn("input_file_too_large:part.stl", failures)

    def test_path_openssl_cannot_replace_trusted_binary(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory) / "openssl"
            fake.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fake.chmod(0o755)
            with patch.dict(os.environ, {"PATH": str(fake.parent)}):
                self.assertNotEqual(package_module._trusted_openssl(), fake)

    def test_ec_keys_are_rejected_for_rsa_release_contract(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            delivery = root / "delivery"
            delivery.mkdir()
            write_binary_stl(delivery / "part.stl", cube_triangles())
            openssl = package_module._trusted_openssl()
            self.assertIsNotNone(openssl)
            private_key = root / "ec-private.pem"
            public_key = root / "ec-public.pem"
            subprocess.run(
                [
                    str(openssl), "ecparam", "-name", "prime256v1", "-genkey",
                    "-noout", "-out", str(private_key),
                ],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                [
                    str(openssl), "pkey", "-in", str(private_key), "-pubout",
                    "-out", str(public_key),
                ],
                check=True,
                capture_output=True,
            )
            report = build_release(
                delivery,
                root / "release.zip",
                "ec-key",
                signing_private_key=private_key,
                trusted_public_key=public_key,
            )
        self.assertFalse(report["valid"])
        self.assertIn("signing_private_key_must_be_rsa", report["failures"])

    def test_invalid_signature_stops_before_geometry_reader(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            delivery = root / "delivery"
            delivery.mkdir()
            (delivery / "part.step").write_text(
                "ISO-10303-21;END-ISO-10303-21;",
                encoding="ascii",
            )
            private_key, public_key = generate_test_keys(root)
            with patch.object(
                package_module,
                "independent_open_check",
                return_value={"valid": True, "failures": []},
            ):
                archive = root / "release.zip"
                report = build_release(
                    delivery,
                    archive,
                    "signed",
                    signing_private_key=private_key,
                    trusted_public_key=public_key,
                )
            self.assertTrue(report["valid"])
            tampered = root / "tampered.zip"
            with zipfile.ZipFile(archive) as source, zipfile.ZipFile(tampered, "w") as target:
                for name in source.namelist():
                    payload = source.read(name)
                    target.writestr(
                        name,
                        b"invalid" if name == "manifest.sig" else payload,
                    )
            with patch.object(package_module, "independent_open_check") as reader:
                checked = validate_release(tampered, trusted_public_key=public_key)
            self.assertFalse(checked["valid"])
            reader.assert_not_called()

    def test_component_expansion_budget_blocks_dag_bomb(self) -> None:
        model = """<?xml version="1.0" encoding="UTF-8"?>
<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
<resources>
<object id="1" type="model"><mesh><vertices>
<vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/><vertex x="0" y="1" z="0"/>
</vertices><triangles><triangle v1="0" v2="1" v3="2"/></triangles></mesh></object>
<object id="2" type="model"><components><component objectid="1"/><component objectid="1"/></components></object>
<object id="3" type="model"><components><component objectid="2"/><component objectid="2"/></components></object>
<object id="4" type="model"><components><component objectid="3"/><component objectid="3"/></components></object>
<object id="5" type="model"><components><component objectid="4"/><component objectid="4"/></components></object>
</resources><build><item objectid="5"/></build></model>"""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "dag.3mf"
            write_3mf(path, model)
            with patch.object(three_mf_module, "MAX_3MF_EXPANDED_TRIANGLES", 10):
                report = validate_3mf(path)
        self.assertFalse(report["valid"])
        self.assertIn("expanded_triangle_limit_exceeded", report["failures"])

    def test_private_key_and_temporary_files_are_never_packaged(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            delivery = root / "delivery"
            delivery.mkdir()
            write_binary_stl(delivery / "part.stl", cube_triangles())
            private_key, public_key = generate_test_keys(root)
            (delivery / "leaked-key.txt").write_bytes(
                b"x" * (129 * 1024)
                + b"\n-----BEGIN ENCRYPTED PRIVATE KEY-----\nsecret"
            )
            (delivery / ".secrets").mkdir()
            (delivery / ".secrets" / "notes.txt").write_text(
                "hidden release material",
                encoding="utf-8",
            )
            (delivery / "debug.tmp.txt").write_text("unfinished", encoding="utf-8")
            report = build_release(
                delivery,
                root / "release.zip",
                "secrets",
                signing_private_key=private_key,
                trusted_public_key=public_key,
            )
        self.assertFalse(report["valid"])
        self.assertIn(
            "private_key_material_forbidden:leaked-key.txt",
            report["failures"],
        )
        self.assertIn(
            "temporary_or_hidden_file_forbidden:.secrets/notes.txt",
            report["failures"],
        )
        self.assertIn(
            "temporary_or_hidden_file_forbidden:debug.tmp.txt",
            report["failures"],
        )

    def test_component_depth_budget_blocks_deep_chain(self) -> None:
        objects = [
            """<object id="1" type="model"><mesh><vertices>
<vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/><vertex x="0" y="1" z="0"/>
</vertices><triangles><triangle v1="0" v2="1" v3="2"/></triangles></mesh></object>"""
        ]
        for object_id in range(2, 12):
            objects.append(
                f'<object id="{object_id}" type="model"><components>'
                f'<component objectid="{object_id - 1}"/></components></object>'
            )
        model = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<model unit="millimeter" '
            'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
            f"<resources>{''.join(objects)}</resources>"
            '<build><item objectid="11"/></build></model>'
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "deep.3mf"
            write_3mf(path, model)
            with patch.object(three_mf_module, "MAX_3MF_COMPONENT_DEPTH", 5):
                report = validate_3mf(path)
        self.assertFalse(report["valid"])
        self.assertIn("component_expansion_depth_limit_exceeded", report["failures"])


if __name__ == "__main__":
    unittest.main()
