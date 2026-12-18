#!/usr/bin/env python3
"""Reopen a model with independent applications and record each result."""

from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import tempfile
from pathlib import Path, PurePosixPath

from toolchain_probe import probe_toolchain


def _run(command: list[str], timeout: int = 90) -> dict:
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {
            "valid": False,
            "command": command,
            "returncode": None,
            "failure": "timeout",
        }
    except OSError as error:
        return {
            "valid": False,
            "command": command,
            "returncode": None,
            "failure": f"launch_failed:{error}",
        }
    combined = "\n".join(
        part.strip() for part in (completed.stdout, completed.stderr) if part.strip()
    )
    return {
        "valid": completed.returncode == 0,
        "command": command,
        "returncode": completed.returncode,
        "output_tail": combined[-4000:],
    }


def _safe_relative_reference(value: str) -> bool:
    path = PurePosixPath(value)
    return (
        bool(value)
        and not path.is_absolute()
        and ".." not in path.parts
        and "\\" not in value
        and "\x00" not in value
    )


def _resolved_asset(model: Path, reference: str) -> Path | None:
    if not _safe_relative_reference(reference):
        return None
    lexical_root = model.parent
    root = lexical_root.resolve()
    candidate = lexical_root / reference
    current = lexical_root
    for component in PurePosixPath(reference).parts:
        current = current / component
        if current.is_symlink():
            return None
    try:
        resolved = candidate.resolve()
    except OSError:
        return None
    if resolved != root and root not in resolved.parents:
        return None
    return resolved if resolved.is_file() else None


def _obj_asset_failures(path: Path) -> list[str]:
    failures: list[str] = []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ["obj_unreadable"]
    material_files: list[Path] = []
    for line in lines:
        fields = line.strip().split(maxsplit=1)
        if len(fields) == 2 and fields[0].lower() == "mtllib":
            reference = fields[1].strip()
            if not _safe_relative_reference(reference):
                failures.append(f"unsafe_obj_asset_reference:{reference}")
                continue
            material = _resolved_asset(path, reference)
            if material is None:
                failures.append(f"missing_obj_material:{reference}")
            else:
                material_files.append(material)
    for material in material_files:
        try:
            material_lines = material.read_text(
                encoding="utf-8",
                errors="replace",
            ).splitlines()
        except OSError:
            failures.append(f"obj_material_unreadable:{material.name}")
            continue
        for line in material_lines:
            fields = line.strip().split(maxsplit=1)
            if (
                len(fields) == 2
                and fields[0].lower()
                in {
                    "map_kd",
                    "map_ka",
                    "map_ks",
                    "map_bump",
                    "bump",
                    "disp",
                    "decal",
                }
            ):
                reference = fields[1].strip().split()[-1]
                if not _safe_relative_reference(reference):
                    failures.append(f"unsafe_obj_texture_reference:{reference}")
                elif _resolved_asset(material, reference) is None:
                    failures.append(f"missing_obj_texture:{reference}")
    return failures


def _gltf_asset_failures(path: Path) -> list[str]:
    if path.suffix.lower() == ".glb":
        return []
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return ["gltf_json_invalid"]
    failures: list[str] = []
    if not isinstance(document, dict):
        return ["gltf_json_invalid"]
    for collection in ("buffers", "images"):
        entries = document.get(collection, [])
        if not isinstance(entries, list):
            failures.append(f"gltf_{collection}_invalid")
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                failures.append(f"gltf_{collection}_entry_invalid")
                continue
            reference = entry.get("uri")
            if not isinstance(reference, str) or reference.startswith("data:"):
                continue
            if not _safe_relative_reference(reference):
                failures.append(f"unsafe_gltf_asset_reference:{reference}")
            elif _resolved_asset(path, reference) is None:
                failures.append(f"missing_gltf_asset:{reference}")
    return failures


def independent_open_check(
    model_path: str | Path,
    require_two_readers: bool = True,
    expected_dimensions_mm: list[float] | tuple[float, float, float] | None = None,
    dimension_tolerance_mm: float = 0.2,
    expected_components: int | None = None,
) -> dict:
    path = Path(model_path).resolve()
    failures: list[str] = []
    checks: list[dict] = []
    if not path.is_file():
        return {
            "valid": False,
            "path": str(path),
            "failures": ["file_not_found"],
            "checks": [],
        }

    suffix = path.suffix.lower()
    expected_dimensions: list[float] | None = None
    if expected_dimensions_mm is not None:
        try:
            expected_dimensions = [float(value) for value in expected_dimensions_mm]
        except (TypeError, ValueError):
            failures.append("invalid_expected_dimensions")
        else:
            if len(expected_dimensions) != 3 or not all(
                math.isfinite(value) and value >= 0 for value in expected_dimensions
            ):
                failures.append("invalid_expected_dimensions")
                expected_dimensions = None
    if not math.isfinite(dimension_tolerance_mm) or dimension_tolerance_mm < 0:
        failures.append("invalid_dimension_tolerance")
    if (
        expected_components is not None
        and (
            not isinstance(expected_components, int)
            or isinstance(expected_components, bool)
            or expected_components <= 0
        )
    ):
        failures.append("invalid_expected_components")

    if suffix == ".stl":
        toolchain = probe_toolchain(["admesh", "assimp"])["tools"]
        if toolchain["admesh"].get("healthy", toolchain["admesh"]["available"]):
            result = _run([toolchain["admesh"]["path"], str(path)])
            result["reader"] = "admesh"
            checks.append(result)
        if toolchain["assimp"].get("healthy", toolchain["assimp"]["available"]):
            result = _run([toolchain["assimp"]["path"], "info", str(path)])
            result["reader"] = "assimp"
            checks.append(result)
    elif suffix in {".obj", ".3mf", ".gltf", ".glb"}:
        toolchain = probe_toolchain(["assimp"])["tools"]
        if suffix == ".obj":
            failures.extend(_obj_asset_failures(path))
        elif suffix in {".gltf", ".glb"}:
            failures.extend(_gltf_asset_failures(path))
        if toolchain["assimp"].get("healthy", toolchain["assimp"]["available"]):
            result = _run([toolchain["assimp"]["path"], "info", str(path)])
            result["reader"] = "assimp"
            checks.append(result)
    elif suffix in {".step", ".stp", ".brep", ".brp"}:
        toolchain = probe_toolchain(["freecadcmd"])["tools"]
        if toolchain["freecadcmd"].get(
            "healthy",
            toolchain["freecadcmd"]["available"],
        ):
            helper = Path(__file__).with_name("freecad_shape_check.py")
            with tempfile.TemporaryDirectory(prefix="freecad-reopen-") as directory:
                output = Path(directory) / "report.json"
                result = _run(
                    [
                        toolchain["freecadcmd"]["path"],
                        str(helper),
                        "--pass",
                        str(path),
                        str(output),
                    ],
                    timeout=180,
                )
                if output.is_file():
                    try:
                        result["shape_report"] = json.loads(
                            output.read_text(encoding="utf-8")
                        )
                    except json.JSONDecodeError:
                        result["valid"] = False
                        result["failure"] = "invalid_freecad_report"
                    else:
                        if not result["shape_report"].get("valid", False):
                            result["valid"] = False
                            result["failure"] = "freecad_shape_invalid"
                else:
                    result["valid"] = False
                    result["failure"] = "freecad_report_missing"
                result["reader"] = "freecad"
                checks.append(result)
    else:
        failures.append(f"unsupported_format:{suffix or 'none'}")

    successful = sum(check["valid"] for check in checks)
    if not checks:
        failures.append("no_independent_reader_available")
    elif not all(check["valid"] for check in checks):
        failures.extend(
            f"reader_failed:{check.get('reader', 'unknown')}"
            for check in checks
            if not check["valid"]
        )
    if require_two_readers and successful < 2:
        failures.append("fewer_than_two_independent_readers")
    measured_dimensions = None
    measured_components = None
    for check in checks:
        shape = check.get("shape_report", {}).get("shape", {})
        dimensions = shape.get("dimensions_mm")
        if isinstance(dimensions, list) and len(dimensions) == 3:
            measured_dimensions = [float(value) for value in dimensions]
            measured_components = shape.get("solids")
            break
        output = check.get("output_tail", "")
        admesh_bounds = [
            re.search(
                rf"Min {axis}\s*=\s*([-+0-9.eE]+),\s*Max {axis}\s*=\s*([-+0-9.eE]+)",
                output,
            )
            for axis in ("X", "Y", "Z")
        ]
        if all(admesh_bounds):
            measured_dimensions = [
                float(match.group(2)) - float(match.group(1))
                for match in admesh_bounds
            ]
            parts_match = re.search(
                r"Number of parts\s*:\s*(\d+)",
                output,
            )
            if parts_match:
                measured_components = int(parts_match.group(1))
            break
        minimum_match = re.search(
            r"Minimum point\s+\(([-+0-9.eE ]+)\)",
            output,
        )
        maximum_match = re.search(
            r"Maximum point\s+\(([-+0-9.eE ]+)\)",
            output,
        )
        if minimum_match and maximum_match:
            minimum = [float(value) for value in minimum_match.group(1).split()]
            maximum = [float(value) for value in maximum_match.group(1).split()]
            if len(minimum) == len(maximum) == 3:
                measured_dimensions = [
                    maximum[index] - minimum[index] for index in range(3)
                ]
                mesh_match = re.search(r"^Meshes:\s+(\d+)", output, re.MULTILINE)
                if mesh_match:
                    measured_components = int(mesh_match.group(1))
                break
    if expected_dimensions is not None:
        if measured_dimensions is None:
            failures.append("dimensions_unavailable")
        elif "invalid_dimension_tolerance" not in failures and any(
            abs(measured_dimensions[index] - expected_dimensions[index])
            > dimension_tolerance_mm
            for index in range(3)
        ):
            failures.append("dimension_mismatch")
    if (
        expected_components is not None
        and "invalid_expected_components" not in failures
    ):
        if measured_components is None:
            failures.append("component_count_unavailable")
        elif measured_components != expected_components:
            failures.append("component_count_mismatch")

    return {
        "valid": not failures,
        "path": str(path),
        "successful_readers": successful,
        "dimensions_mm": measured_dimensions,
        "components": measured_components,
        "failures": failures,
        "checks": checks,
    }


def main() -> None:  # pragma: no cover - CLI wrapper
    parser = argparse.ArgumentParser(
        description="Reopen a model with independent CAD/mesh readers."
    )
    parser.add_argument("model", type=Path)
    parser.add_argument(
        "--allow-one-reader",
        action="store_true",
        help="Accept one independent reader when the format has limited local support.",
    )
    parser.add_argument(
        "--expected-dimensions",
        type=float,
        nargs=3,
        metavar=("X", "Y", "Z"),
    )
    parser.add_argument("--dimension-tolerance", type=float, default=0.2)
    parser.add_argument("--expected-components", type=int)
    parser.add_argument("--output", type=Path)
    arguments = parser.parse_args()
    report = independent_open_check(
        arguments.model,
        require_two_readers=not arguments.allow_one_reader,
        expected_dimensions_mm=arguments.expected_dimensions,
        dimension_tolerance_mm=arguments.dimension_tolerance,
        expected_components=arguments.expected_components,
    )
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if arguments.output:
        arguments.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    raise SystemExit(0 if report["valid"] else 1)


if __name__ == "__main__":  # pragma: no cover
    main()
