#!/usr/bin/env python3
"""Render an OpenSCAD source and immediately audit the exported STL."""

from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

from mesh_audit import audit_stl
from toolchain_probe import probe_toolchain


def export_openscad(
    source: str | Path,
    output: str | Path,
    definitions: list[str] | None = None,
) -> dict:
    source_path = Path(source).resolve()
    requested_output = Path(output).expanduser()
    if requested_output.is_symlink():
        return {"valid": False, "failures": ["output_symlink_forbidden"]}
    output_path = requested_output.resolve()
    failures: list[str] = []
    openscad = probe_toolchain(["openscad"])["tools"]["openscad"]
    executable = openscad["path"]
    if executable is None or not openscad.get("healthy", True):
        return {"valid": False, "failures": ["openscad_not_found"]}
    if not source_path.is_file():
        return {"valid": False, "failures": ["source_not_found"]}
    if source_path == output_path:
        return {"valid": False, "failures": ["source_overwrite_forbidden"]}
    if output_path.suffix.lower() != ".stl":
        return {"valid": False, "failures": ["output_must_be_stl"]}

    output_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{output_path.stem}-",
        suffix=output_path.suffix or ".stl",
        dir=output_path.parent,
    )
    try:
        import os

        os.close(descriptor)
    except OSError:
        pass
    temporary_output = Path(temporary_name)
    temporary_output.unlink(missing_ok=True)
    command = [
        executable,
        "--hardwarnings",
        "--check-parameters",
        "true",
        "--check-parameter-ranges",
        "true",
        "--export-format",
        "binstl",
        "-o",
        str(temporary_output),
    ]
    for definition in definitions or []:
        command.extend(["-D", definition])
    command.append(str(source_path))

    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        temporary_output.unlink(missing_ok=True)
        return {
            "valid": False,
            "command": command,
            "failures": [f"openscad_launch_failed:{error}"],
        }

    if completed.returncode != 0:
        failures.append("openscad_render_failed")
    if not temporary_output.is_file() or temporary_output.stat().st_size == 0:
        failures.append("stl_not_created")
        audit = None
    else:
        audit = audit_stl(temporary_output)
        if not audit["valid"]:
            failures.extend(f"mesh_audit:{failure}" for failure in audit["failures"])
    if failures:
        temporary_output.unlink(missing_ok=True)
    else:
        temporary_output.replace(output_path)

    return {
        "valid": not failures,
        "source": str(source_path),
        "output": str(output_path),
        "command": command,
        "returncode": completed.returncode,
        "stdout": completed.stdout[-4000:],
        "stderr": completed.stderr[-4000:],
        "failures": failures,
        "mesh_audit": audit,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Export OpenSCAD to binary STL and audit it."
    )
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "-D",
        "--define",
        action="append",
        default=[],
        help='OpenSCAD definition such as part="front_shell".',
    )
    parser.add_argument("--report", type=Path)
    arguments = parser.parse_args()
    report = export_openscad(arguments.source, arguments.output, arguments.define)
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if arguments.report:
        arguments.report.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    raise SystemExit(0 if report["valid"] else 1)


if __name__ == "__main__":
    main()
