from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

import independent_open_check as reader_module
import toolchain_probe as probe_module


def available_tools(*names: str) -> dict:
    requested = set(names)
    return {
        "tools": {
            name: {
                "available": name in requested,
                "healthy": name in requested,
                "path": f"/tools/{name}" if name in requested else None,
                "version": "",
            }
            for name in probe_module.TOOLS
        }
    }


class ToolchainProbeTests(unittest.TestCase):
    @patch.object(probe_module, "_trusted_executable", return_value=True)
    @patch.object(probe_module.subprocess, "run")
    @patch.object(probe_module.shutil, "which")
    def test_probe_discovers_commands_and_versions(
        self,
        which,
        run,
        _trusted,
    ) -> None:
        which.side_effect = lambda command: f"/usr/bin/{command}"
        run.return_value = CompletedProcess(
            ["tool", "--version"],
            0,
            stdout="Tool 1.2\n",
            stderr="",
        )

        report = probe_module.probe_toolchain()

        self.assertTrue(report["valid"])
        self.assertEqual(report["available_count"], len(probe_module.TOOLS))
        self.assertEqual(report["tools"]["blender"]["version"], "Tool 1.2")

    @patch.object(probe_module.subprocess, "run", side_effect=OSError("boom"))
    def test_version_failure_is_unhealthy(self, _run) -> None:
        self.assertEqual(
            probe_module._version("/bad/tool", ["--version"]),
            (False, "", "launch_failed"),
        )


class IndependentReaderTests(unittest.TestCase):
    @patch.object(reader_module.subprocess, "run")
    def test_run_reports_success_timeout_and_launch_failure(self, run) -> None:
        run.return_value = CompletedProcess(
            ["reader"],
            0,
            stdout="  opened  ",
            stderr=" warning ",
        )
        success = reader_module._run(["reader"])
        run.side_effect = subprocess.TimeoutExpired(["reader"], 2)
        timeout = reader_module._run(["reader"], timeout=2)
        run.side_effect = OSError("missing executable")
        launch = reader_module._run(["reader"])

        self.assertTrue(success["valid"])
        self.assertEqual(success["output_tail"], "opened\nwarning")
        self.assertEqual(timeout["failure"], "timeout")
        self.assertIsNone(timeout["returncode"])
        self.assertEqual(launch["failure"], "launch_failed:missing executable")

    def test_reference_and_asset_resolution_security(self) -> None:
        self.assertTrue(reader_module._safe_relative_reference("textures/diffuse.png"))
        for unsafe in ("", "/absolute", "../escape", "a\\b", "bad\x00name"):
            with self.subTest(unsafe=unsafe):
                self.assertFalse(reader_module._safe_relative_reference(unsafe))

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            model = root / "part.obj"
            model.write_text("o part\n", encoding="utf-8")
            texture = root / "textures" / "diffuse.png"
            texture.parent.mkdir()
            texture.write_bytes(b"texture")
            link = root / "linked.png"
            link.symlink_to(texture)

            self.assertEqual(
                reader_module._resolved_asset(model, "textures/diffuse.png"),
                texture.resolve(),
            )
            self.assertIsNone(reader_module._resolved_asset(model, "missing.png"))
            self.assertIsNone(reader_module._resolved_asset(model, "../escape"))
            self.assertIsNone(reader_module._resolved_asset(model, "linked.png"))

    def test_obj_asset_contracts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(
                reader_module._obj_asset_failures(root),
                ["obj_unreadable"],
            )

            model = root / "part.obj"
            material = root / "part.mtl"
            existing = root / "existing.png"
            existing.write_bytes(b"texture")
            model.write_text(
                "mtllib ../unsafe.mtl\n"
                "mtllib missing.mtl\n"
                "mtllib part.mtl\n",
                encoding="utf-8",
            )
            material.write_text(
                "map_Kd existing.png\n"
                "map_Ks missing.png\n"
                "bump ../unsafe.png\n",
                encoding="utf-8",
            )
            failures = reader_module._obj_asset_failures(model)

        self.assertIn("unsafe_obj_asset_reference:../unsafe.mtl", failures)
        self.assertIn("missing_obj_material:missing.mtl", failures)
        self.assertIn("missing_obj_texture:missing.png", failures)
        self.assertIn("unsafe_obj_texture_reference:../unsafe.png", failures)
        self.assertNotIn("missing_obj_texture:existing.png", failures)

    def test_gltf_asset_contracts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            glb = root / "part.glb"
            glb.write_bytes(b"glTF")
            self.assertEqual(reader_module._gltf_asset_failures(glb), [])

            invalid = root / "invalid.gltf"
            invalid.write_text("{", encoding="utf-8")
            self.assertEqual(
                reader_module._gltf_asset_failures(invalid),
                ["gltf_json_invalid"],
            )
            scalar = root / "scalar.gltf"
            scalar.write_text("[]", encoding="utf-8")
            self.assertEqual(
                reader_module._gltf_asset_failures(scalar),
                ["gltf_json_invalid"],
            )

            (root / "mesh.bin").write_bytes(b"mesh")
            mixed = root / "mixed.gltf"
            mixed.write_text(
                json.dumps(
                    {
                        "buffers": [
                            "bad entry",
                            {"uri": "data:application/octet-stream;base64,AA=="},
                            {"uri": "mesh.bin"},
                            {"uri": "../escape.bin"},
                            {"uri": "missing.bin"},
                        ],
                        "images": "not a list",
                    }
                ),
                encoding="utf-8",
            )
            failures = reader_module._gltf_asset_failures(mixed)

        self.assertIn("gltf_buffers_entry_invalid", failures)
        self.assertIn("gltf_images_invalid", failures)
        self.assertIn("unsafe_gltf_asset_reference:../escape.bin", failures)
        self.assertIn("missing_gltf_asset:missing.bin", failures)
        self.assertNotIn("missing_gltf_asset:mesh.bin", failures)

    @patch.object(reader_module, "_run")
    @patch.object(reader_module, "probe_toolchain")
    def test_reader_failures_and_mesh_measurements(self, probe, run) -> None:
        probe.return_value = available_tools("admesh", "assimp")
        run.side_effect = (
            {
                "valid": True,
                "returncode": 0,
                "output_tail": (
                    "Minimum point (0 0 0)\n"
                    "Maximum point (10 20 30)\n"
                    "Meshes: 2\n"
                ),
            },
            {"valid": False, "returncode": 2, "output_tail": "cannot open"},
        )
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory) / "part.stl"
            model.write_bytes(b"mesh")
            report = reader_module.independent_open_check(
                model,
                expected_dimensions_mm=[10, 20, 31],
                dimension_tolerance_mm=0.1,
                expected_components=3,
            )

        self.assertEqual(report["dimensions_mm"], [10.0, 20.0, 30.0])
        self.assertEqual(report["components"], 2)
        self.assertIn("reader_failed:assimp", report["failures"])
        self.assertIn("dimension_mismatch", report["failures"])
        self.assertIn("component_count_mismatch", report["failures"])

    @patch.object(reader_module, "probe_toolchain")
    def test_invalid_contracts_and_unavailable_measurements(self, probe) -> None:
        probe.return_value = available_tools()
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory) / "part.stl"
            model.write_bytes(b"mesh")
            report = reader_module.independent_open_check(
                model,
                expected_dimensions_mm=["bad"],
                dimension_tolerance_mm=float("nan"),
                expected_components=True,
            )
            unavailable = reader_module.independent_open_check(
                model,
                require_two_readers=False,
                expected_dimensions_mm=[1, 2, 3],
                expected_components=1,
            )

        self.assertIn("invalid_expected_dimensions", report["failures"])
        self.assertIn("invalid_dimension_tolerance", report["failures"])
        self.assertIn("invalid_expected_components", report["failures"])
        self.assertIn("no_independent_reader_available", report["failures"])
        self.assertIn("dimensions_unavailable", unavailable["failures"])
        self.assertIn("component_count_unavailable", unavailable["failures"])

    @patch.object(reader_module, "_run")
    @patch.object(reader_module, "probe_toolchain")
    def test_freecad_report_failure_modes(self, probe, run) -> None:
        probe.return_value = available_tools("freecadcmd")
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory) / "part.step"
            model.write_text("ISO-10303-21;", encoding="utf-8")

            def invalid_json(command, timeout):
                Path(command[-1]).write_text("{", encoding="utf-8")
                return {"valid": True, "returncode": 0, "output_tail": ""}

            run.side_effect = invalid_json
            invalid = reader_module.independent_open_check(
                model,
                require_two_readers=False,
            )

            def invalid_shape(command, timeout):
                Path(command[-1]).write_text(
                    '{"valid": false, "shape": {}}',
                    encoding="utf-8",
                )
                return {"valid": True, "returncode": 0, "output_tail": ""}

            run.side_effect = invalid_shape
            shape = reader_module.independent_open_check(
                model,
                require_two_readers=False,
            )
            run.side_effect = lambda _command, timeout: {
                "valid": True,
                "returncode": 0,
                "output_tail": "",
            }
            missing = reader_module.independent_open_check(
                model,
                require_two_readers=False,
            )

        self.assertEqual(invalid["checks"][0]["failure"], "invalid_freecad_report")
        self.assertIn("reader_failed:freecad", invalid["failures"])
        self.assertEqual(shape["checks"][0]["failure"], "freecad_shape_invalid")
        self.assertEqual(missing["checks"][0]["failure"], "freecad_report_missing")

    def test_missing_file_is_rejected(self) -> None:
        report = reader_module.independent_open_check("/definitely/missing.stl")
        self.assertFalse(report["valid"])
        self.assertIn("file_not_found", report["failures"])

    @patch.object(reader_module, "_run")
    @patch.object(reader_module, "probe_toolchain")
    def test_stl_passes_two_independent_readers(self, probe, run) -> None:
        probe.return_value = available_tools("admesh", "assimp")
        run.return_value = {"valid": True, "returncode": 0, "output_tail": ""}
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory) / "part.stl"
            model.write_bytes(b"placeholder")

            report = reader_module.independent_open_check(model)

        self.assertTrue(report["valid"])
        self.assertEqual(report["successful_readers"], 2)

    @patch.object(reader_module, "_run")
    @patch.object(reader_module, "probe_toolchain")
    def test_one_reader_is_insufficient_when_two_required(self, probe, run) -> None:
        probe.return_value = available_tools("assimp")
        run.return_value = {"valid": True, "returncode": 0, "output_tail": ""}
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory) / "part.obj"
            model.write_text("o part\n", encoding="utf-8")

            report = reader_module.independent_open_check(model)

        self.assertFalse(report["valid"])
        self.assertIn("fewer_than_two_independent_readers", report["failures"])

    @patch.object(reader_module, "probe_toolchain")
    def test_unsupported_format_is_rejected(self, probe) -> None:
        probe.return_value = available_tools()
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory) / "part.xyz"
            model.write_text("data", encoding="utf-8")

            report = reader_module.independent_open_check(
                model,
                require_two_readers=False,
            )

        self.assertFalse(report["valid"])
        self.assertIn("unsupported_format:.xyz", report["failures"])

    @patch.object(reader_module, "_run")
    @patch.object(reader_module, "probe_toolchain")
    def test_obj_missing_material_is_rejected(self, probe, run) -> None:
        probe.return_value = available_tools("assimp")
        run.return_value = {"valid": True, "returncode": 0, "output_tail": ""}
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory) / "part.obj"
            model.write_text("mtllib missing.mtl\no part\n", encoding="utf-8")
            report = reader_module.independent_open_check(
                model,
                require_two_readers=False,
            )

        self.assertFalse(report["valid"])
        self.assertIn("missing_obj_material:missing.mtl", report["failures"])

    @patch.object(reader_module, "_run")
    @patch.object(reader_module, "probe_toolchain")
    def test_gltf_missing_buffer_is_rejected(self, probe, run) -> None:
        probe.return_value = available_tools("assimp")
        run.return_value = {"valid": True, "returncode": 0, "output_tail": ""}
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory) / "part.gltf"
            model.write_text(
                '{"asset":{"version":"2.0"},"buffers":[{"uri":"mesh.bin"}]}',
                encoding="utf-8",
            )
            report = reader_module.independent_open_check(
                model,
                require_two_readers=False,
            )

        self.assertFalse(report["valid"])
        self.assertIn("missing_gltf_asset:mesh.bin", report["failures"])

    @patch.object(reader_module, "_run")
    @patch.object(reader_module, "probe_toolchain")
    def test_step_arguments_use_freecad_pass_channel(self, probe, run) -> None:
        probe.return_value = available_tools("freecadcmd")

        def create_report(command, timeout):
            self.assertIn("--pass", command)
            output = Path(command[-1])
            output.write_text(
                json.dumps(
                    {
                        "valid": True,
                        "failures": [],
                        "shape": {
                            "solids": 1,
                            "volume_mm3": 1.0,
                            "dimensions_mm": [1.0, 1.0, 1.0],
                        },
                    }
                ),
                encoding="utf-8",
            )
            return {"valid": True, "returncode": 0, "output_tail": ""}

        run.side_effect = create_report
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory) / "part.step"
            model.write_text("ISO-10303-21;", encoding="utf-8")

            report = reader_module.independent_open_check(
                model,
                require_two_readers=False,
            )

        self.assertTrue(report["valid"])
        self.assertEqual(report["successful_readers"], 1)

    @patch.object(reader_module.subprocess, "run")
    def test_run_records_process_failure(self, run) -> None:
        run.return_value = CompletedProcess(
            ["reader", "part.stl"],
            2,
            stdout="",
            stderr="cannot open",
        )
        report = reader_module._run(["reader", "part.stl"])
        self.assertFalse(report["valid"])
        self.assertEqual(report["returncode"], 2)
        self.assertIn("cannot open", report["output_tail"])


if __name__ == "__main__":
    unittest.main()
