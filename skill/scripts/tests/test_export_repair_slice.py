from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired
from unittest.mock import patch

import openscad_export as openscad_module
import repair_stl_copy as repair_module
import slice_smoke_test as slice_module
from test_mesh_audit import cube_triangles, write_binary_stl


def healthy_tool(name: str, path: str | None) -> dict:
    return {
        "tools": {
            name: {
                "available": path is not None,
                "healthy": path is not None,
                "path": path,
                "version": "test",
            }
        }
    }


class OpenScadExportTests(unittest.TestCase):
    def test_preconditions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "part.scad"
            source.write_text("cube(1);", encoding="utf-8")
            target = root / "target.stl"
            link = root / "link.stl"
            link.symlink_to(target)

            symlink = openscad_module.export_openscad(source, link)
            with patch.object(
                openscad_module,
                "probe_toolchain",
                return_value=healthy_tool("openscad", None),
            ):
                no_tool = openscad_module.export_openscad(source, target)
            with patch.object(
                openscad_module,
                "probe_toolchain",
                return_value=healthy_tool("openscad", "/tools/openscad"),
            ):
                missing = openscad_module.export_openscad(root / "missing.scad", target)
                wrong_type = openscad_module.export_openscad(source, root / "part.obj")

        self.assertEqual(symlink["failures"], ["output_symlink_forbidden"])
        self.assertEqual(no_tool["failures"], ["openscad_not_found"])
        self.assertEqual(missing["failures"], ["source_not_found"])
        self.assertEqual(wrong_type["failures"], ["output_must_be_stl"])

    @patch.object(openscad_module, "audit_stl")
    @patch.object(openscad_module.subprocess, "run")
    @patch.object(openscad_module, "probe_toolchain")
    def test_render_and_mesh_failures_remove_temporary_output(
        self,
        probe,
        run,
        audit,
    ) -> None:
        probe.return_value = healthy_tool("openscad", "/tools/openscad")
        audit.return_value = {"valid": False, "failures": ["boundary_edges"]}

        def create_invalid_output(command, **_kwargs):
            Path(command[command.index("-o") + 1]).write_bytes(b"invalid stl")
            return CompletedProcess(command, 3, stdout="out", stderr="render error")

        run.side_effect = create_invalid_output
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "part.scad"
            output = root / "part.stl"
            source.write_text("cube(1);", encoding="utf-8")
            report = openscad_module.export_openscad(
                source,
                output,
                definitions=["size=10", 'part="shell"'],
            )

            self.assertFalse(output.exists())
        self.assertIn("openscad_render_failed", report["failures"])
        self.assertIn("mesh_audit:boundary_edges", report["failures"])
        self.assertEqual(report["command"].count("-D"), 2)
        self.assertEqual(report["returncode"], 3)
        self.assertEqual(report["mesh_audit"], audit.return_value)

    @patch.object(openscad_module.subprocess, "run")
    @patch.object(openscad_module, "probe_toolchain")
    def test_successful_process_without_output_is_rejected(self, probe, run) -> None:
        probe.return_value = healthy_tool("openscad", "/tools/openscad")
        run.return_value = CompletedProcess(
            ["/tools/openscad"],
            0,
            stdout="done",
            stderr="",
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "part.scad"
            source.write_text("cube(1);", encoding="utf-8")
            report = openscad_module.export_openscad(source, root / "part.stl")

        self.assertEqual(report["failures"], ["stl_not_created"])
        self.assertIsNone(report["mesh_audit"])

    @patch.object(openscad_module, "probe_toolchain")
    def test_source_overwrite_is_forbidden(self, probe) -> None:
        probe.return_value = healthy_tool("openscad", "/tools/openscad")
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "model.scad"
            source.write_text("cube(1);", encoding="utf-8")
            report = openscad_module.export_openscad(source, source)

        self.assertFalse(report["valid"])
        self.assertIn("source_overwrite_forbidden", report["failures"])

    @patch.object(openscad_module.subprocess, "run")
    @patch.object(openscad_module, "probe_toolchain")
    def test_launch_failure_preserves_existing_output(self, probe, run) -> None:
        probe.return_value = healthy_tool("openscad", "/tools/openscad")
        run.side_effect = OSError("cannot launch")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "model.scad"
            output = root / "model.stl"
            source.write_text("cube(1);", encoding="utf-8")
            output.write_bytes(b"existing")
            report = openscad_module.export_openscad(source, output)

            self.assertEqual(output.read_bytes(), b"existing")
        self.assertFalse(report["valid"])
        self.assertTrue(report["failures"][0].startswith("openscad_launch_failed:"))

    @patch.object(openscad_module.subprocess, "run")
    @patch.object(openscad_module, "probe_toolchain")
    def test_successful_export_is_audited_and_replaces_output(
        self,
        probe,
        run,
    ) -> None:
        probe.return_value = healthy_tool("openscad", "/tools/openscad")

        def create_output(command, **_kwargs):
            output = Path(command[command.index("-o") + 1])
            write_binary_stl(output, cube_triangles())
            return CompletedProcess(command, 0, stdout="ok", stderr="")

        run.side_effect = create_output
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "model.scad"
            output = root / "model.stl"
            source.write_text("cube([10,10,10]);", encoding="utf-8")
            report = openscad_module.export_openscad(source, output)

        self.assertTrue(report["valid"])
        self.assertEqual(report["mesh_audit"]["mesh"]["facets"], 12)


class RepairTests(unittest.TestCase):
    def test_preconditions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.stl"
            source.write_bytes(b"mesh")
            target = root / "target.stl"
            link = root / "link.stl"
            link.symlink_to(target)
            link_report = repair_module.repair_stl_copy(
                source,
                link,
                "normals",
                "R1",
                "R2",
            )
            overwrite = repair_module.repair_stl_copy(
                source,
                source,
                "normals",
                "R1",
                "R2",
            )
            revision = repair_module.repair_stl_copy(
                source,
                target,
                "normals",
                "R1",
                "R1",
            )
            threshold = repair_module.repair_stl_copy(
                source,
                target,
                "normals",
                "R1",
                "R2",
                max_volume_change_percent=-1,
            )
            mode = repair_module.repair_stl_copy(
                source,
                target,
                "unknown",
                "R1",
                "R2",
            )
            missing = repair_module.repair_stl_copy(
                root / "missing.stl",
                target,
                "normals",
                "R1",
                "R2",
            )

        self.assertEqual(link_report["failures"], ["output_symlink_forbidden"])
        self.assertEqual(overwrite["failures"], ["source_overwrite_forbidden"])
        self.assertEqual(revision["failures"], ["repair_revision_contract_invalid"])
        self.assertEqual(threshold["failures"], ["repair_threshold_invalid"])
        self.assertEqual(mode["failures"], ["unsupported_repair_mode"])
        self.assertEqual(missing["failures"], ["source_not_found"])

    @patch.object(repair_module, "audit_stl")
    @patch.object(repair_module.subprocess, "run")
    @patch.object(repair_module, "probe_toolchain")
    def test_success_records_hashes_changes_and_mode_command(
        self,
        probe,
        run,
        audit,
    ) -> None:
        probe.return_value = healthy_tool("admesh", "/tools/admesh")
        mesh = {
            "facets": 0,
            "components": 1,
            "boundary_edges": 0,
            "non_manifold_edges": 0,
            "degenerate_faces": 0,
            "duplicate_faces": 0,
            "volume_mm3": 0.0,
            "dimensions_mm": [1.0, 1.0, 1.0],
        }
        audit.side_effect = (
            {"valid": True, "failures": [], "mesh": mesh},
            {"valid": True, "failures": [], "mesh": dict(mesh)},
        )

        def create_output(command, **_kwargs):
            output_argument = next(
                value for value in command if value.startswith("--write-binary-stl=")
            )
            Path(output_argument.split("=", 1)[1]).write_bytes(b"repaired")
            return CompletedProcess(command, 0, stdout="fixed", stderr="")

        run.side_effect = create_output
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.stl"
            output = root / "output.stl"
            source.write_bytes(b"source")
            report = repair_module.repair_stl_copy(
                source,
                output,
                "fill-holes",
                "R1",
                "R2",
                expected_components=1,
            )

            self.assertEqual(output.read_bytes(), b"repaired")
        self.assertTrue(report["valid"], report["failures"])
        self.assertEqual(report["acceptance"], "NEVER_AUTO_ACCEPT")
        self.assertEqual(len(report["source_sha256"]), 64)
        self.assertEqual(len(report["output_sha256"]), 64)
        self.assertIn("--fill-holes", report["command"])
        self.assertEqual(report["changes"]["facets"], {"before": 0, "after": 0})

    @patch.object(repair_module, "audit_stl")
    @patch.object(repair_module.subprocess, "run")
    @patch.object(repair_module, "probe_toolchain")
    def test_repair_output_failures_and_thresholds(
        self,
        probe,
        run,
        audit,
    ) -> None:
        probe.return_value = healthy_tool("admesh", "/tools/admesh")
        before_mesh = {
            "facets": 100,
            "components": 1,
            "boundary_edges": 0,
            "non_manifold_edges": 0,
            "degenerate_faces": 0,
            "duplicate_faces": 0,
            "volume_mm3": 100.0,
            "dimensions_mm": [10.0, 10.0, 10.0],
        }
        after_mesh = {
            **before_mesh,
            "facets": 120,
            "components": 2,
            "volume_mm3": 120.0,
            "dimensions_mm": [11.0, 10.0, 10.0],
        }
        audit.side_effect = (
            {"valid": True, "failures": [], "mesh": before_mesh},
            {
                "valid": False,
                "failures": ["boundary_edges"],
                "mesh": after_mesh,
            },
        )

        def create_output(command, **_kwargs):
            output_argument = next(
                value for value in command if value.startswith("--write-binary-stl=")
            )
            Path(output_argument.split("=", 1)[1]).write_bytes(b"bad repair")
            return CompletedProcess(command, 4, stdout="", stderr="failed")

        run.side_effect = create_output
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.stl"
            output = root / "output.stl"
            source.write_bytes(b"source")
            report = repair_module.repair_stl_copy(
                source,
                output,
                "nearby",
                "R1",
                "R2",
                max_dimension_change_mm=0.1,
                max_volume_change_percent=1,
                max_facet_change_percent=1,
                expected_components=1,
            )

            self.assertFalse(output.exists())
        expected = {
            "admesh_repair_failed",
            "repaired_mesh:boundary_edges",
            "repair_component_count_mismatch",
            "repair_dimension_change_exceeded",
            "repair_volume_change_exceeded",
            "repair_facet_change_exceeded",
        }
        self.assertTrue(expected.issubset(report["failures"]), report["failures"])
        self.assertIsNone(report["output_sha256"])
        self.assertEqual(report["changes"]["components"]["after"], 2)

    @patch.object(repair_module, "audit_stl")
    @patch.object(repair_module.subprocess, "run")
    @patch.object(repair_module, "probe_toolchain")
    def test_missing_repair_output_is_reported(self, probe, run, audit) -> None:
        probe.return_value = healthy_tool("admesh", "/tools/admesh")
        audit.return_value = {"valid": True, "failures": [], "mesh": {}}
        run.return_value = CompletedProcess(["admesh"], 0, stdout="", stderr="")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.stl"
            source.write_bytes(b"source")
            report = repair_module.repair_stl_copy(
                source,
                root / "output.stl",
                "remove-unconnected",
                "R1",
                "R2",
            )

        self.assertEqual(report["failures"], ["repair_output_missing"])
        self.assertIsNone(report["after"])

    @patch.object(repair_module, "probe_toolchain")
    def test_missing_repair_tool_is_blocked(self, probe) -> None:
        probe.return_value = {
            "tools": {
                "admesh": {
                    "available": False,
                    "healthy": False,
                    "path": None,
                }
            }
        }
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.stl"
            write_binary_stl(source, cube_triangles())
            report = repair_module.repair_stl_copy(
                source,
                Path(directory) / "out.stl",
                "normals",
                source_revision="R1",
                output_revision="R2",
            )
        self.assertFalse(report["valid"])
        self.assertIn("admesh_not_found", report["failures"])

    @patch.object(repair_module.subprocess, "run", side_effect=TimeoutExpired("admesh", 1))
    @patch.object(repair_module, "probe_toolchain")
    def test_timeout_preserves_existing_output(self, probe, _run) -> None:
        probe.return_value = healthy_tool("admesh", "/tools/admesh")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.stl"
            output = root / "output.stl"
            write_binary_stl(source, cube_triangles())
            output.write_bytes(b"existing")
            report = repair_module.repair_stl_copy(
                source,
                output,
                "normals",
                source_revision="R1",
                output_revision="R2",
            )

            self.assertEqual(output.read_bytes(), b"existing")
        self.assertFalse(report["valid"])
        self.assertTrue(report["failures"][0].startswith("admesh_launch_failed:"))


class SliceSmokeTests(unittest.TestCase):
    @patch.object(slice_module, "probe_toolchain")
    def test_model_and_profile_preconditions(self, probe) -> None:
        probe.return_value = healthy_tool("prusaslicer", "/tools/prusaslicer")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            missing_model = slice_module.slice_smoke_test(
                root / "missing.stl",
                root / "missing.ini",
            )
            model = root / "part.stl"
            model.write_bytes(b"mesh")
            missing_profile = slice_module.slice_smoke_test(
                model,
                root / "missing.ini",
            )

        self.assertEqual(missing_model["failures"], ["model_not_found"])
        self.assertEqual(missing_profile["failures"], ["profile_not_found"])

    @patch.object(slice_module.subprocess, "run", side_effect=OSError("cannot launch"))
    @patch.object(slice_module, "probe_toolchain")
    def test_launch_failure_is_structured(self, probe, _run) -> None:
        probe.return_value = healthy_tool("prusaslicer", "/tools/prusaslicer")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            model = root / "part.stl"
            profile = root / "profile.ini"
            model.write_bytes(b"mesh")
            profile.write_text("[print]\n", encoding="utf-8")
            report = slice_module.slice_smoke_test(model, profile)

        self.assertTrue(
            report["failures"][0].startswith("slicer_launch_failed:"),
            report["failures"],
        )
        self.assertIn("--export-gcode", report["command"])

    @patch.object(slice_module.subprocess, "run")
    @patch.object(slice_module, "probe_toolchain")
    def test_failed_slice_without_gcode(self, probe, run) -> None:
        probe.return_value = healthy_tool("prusaslicer", "/tools/prusaslicer")
        run.return_value = CompletedProcess(
            ["/tools/prusaslicer"],
            2,
            stdout="",
            stderr="failed",
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            model = root / "part.stl"
            profile = root / "profile.ini"
            model.write_bytes(b"mesh")
            profile.write_text("[print]\n", encoding="utf-8")
            report = slice_module.slice_smoke_test(model, profile)

        self.assertEqual(report["layers"], 0)
        self.assertEqual(report["extrusion_moves"], 0)
        self.assertIn("slicer_failed", report["failures"])
        self.assertIn("gcode_not_created", report["failures"])

    @patch.object(slice_module.subprocess, "run")
    @patch.object(slice_module, "probe_toolchain")
    def test_legacy_layers_warning_allowlist_and_blocker(self, probe, run) -> None:
        probe.return_value = healthy_tool("prusaslicer", "/tools/prusaslicer")

        def create_gcode(command, **_kwargs):
            output = Path(command[command.index("--output") + 1])
            output.write_text(
                "; layer num/1\n"
                "G0 X0 E-1\n"
                "G1 X1 E0\n"
                "G1 X2 E0.25\n",
                encoding="utf-8",
            )
            return CompletedProcess(
                command,
                0,
                stdout="Nothing to print\nFATAL ERROR",
                stderr="",
            )

        run.side_effect = create_gcode
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            model = root / "part.stl"
            profile = root / "profile.ini"
            model.write_bytes(b"mesh")
            profile.write_text("[print]\n", encoding="utf-8")
            report = slice_module.slice_smoke_test(
                model,
                profile,
                allowed_warnings=["  NOTHING TO PRINT  "],
            )

        self.assertEqual(report["layers"], 1)
        self.assertEqual(report["extrusion_moves"], 1)
        self.assertNotIn(
            "slicer_log_blocker:nothing_to_print",
            report["failures"],
        )
        self.assertIn("slicer_log_blocker:fatal_error", report["failures"])

    @patch.object(slice_module.subprocess, "run")
    @patch.object(slice_module, "probe_toolchain")
    def test_gcode_without_layers_is_rejected(self, probe, run) -> None:
        probe.return_value = healthy_tool("prusaslicer", "/tools/prusaslicer")

        def create_gcode(command, **_kwargs):
            Path(command[command.index("--output") + 1]).write_text(
                "G1 X1 E0.1\n",
                encoding="utf-8",
            )
            return CompletedProcess(command, 0, stdout="", stderr="")

        run.side_effect = create_gcode
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            model = root / "part.stl"
            profile = root / "profile.ini"
            model.write_bytes(b"mesh")
            profile.write_text("[print]\n", encoding="utf-8")
            report = slice_module.slice_smoke_test(model, profile)

        self.assertEqual(report["failures"], ["no_layers_detected"])

    @patch.object(slice_module, "probe_toolchain")
    def test_missing_slicer_is_blocked(self, probe) -> None:
        probe.return_value = {
            "tools": {
                "prusaslicer": {
                    "available": False,
                    "healthy": False,
                    "path": None,
                }
            }
        }
        report = slice_module.slice_smoke_test("part.stl", "profile.ini")
        self.assertFalse(report["valid"])
        self.assertIn("prusaslicer_not_found", report["failures"])

    @patch.object(slice_module.subprocess, "run")
    @patch.object(slice_module, "probe_toolchain")
    def test_slice_requires_layers_and_extrusion(self, probe, run) -> None:
        probe.return_value = healthy_tool("prusaslicer", "/tools/prusaslicer")

        def write_gcode(command, **_kwargs):
            output = Path(command[command.index("--output") + 1])
            output.write_text(";LAYER_CHANGE\nG1 X1 Y1\n", encoding="utf-8")
            return CompletedProcess(command, 0, stdout="", stderr="")

        run.side_effect = write_gcode
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            model = root / "part.stl"
            profile = root / "profile.ini"
            model.write_bytes(b"model")
            profile.write_text("[print]\n", encoding="utf-8")
            report = slice_module.slice_smoke_test(model, profile)

        self.assertFalse(report["valid"])
        self.assertIn("no_extrusion_moves_detected", report["failures"])

    @patch.object(slice_module.subprocess, "run")
    @patch.object(slice_module, "probe_toolchain")
    def test_slice_with_layers_and_extrusion_passes(self, probe, run) -> None:
        probe.return_value = healthy_tool("prusaslicer", "/tools/prusaslicer")

        def write_gcode(command, **_kwargs):
            output = Path(command[command.index("--output") + 1])
            output.write_text(
                ";LAYER_CHANGE\nG1 X1 Y1 E0.25\n",
                encoding="utf-8",
            )
            return CompletedProcess(command, 0, stdout="sliced", stderr="")

        run.side_effect = write_gcode
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            model = root / "part.stl"
            profile = root / "profile.ini"
            model.write_bytes(b"model")
            profile.write_text("[print]\n", encoding="utf-8")
            report = slice_module.slice_smoke_test(model, profile)

        self.assertTrue(report["valid"])
        self.assertEqual(report["layers"], 1)
        self.assertEqual(report["extrusion_moves"], 1)


if __name__ == "__main__":
    unittest.main()
