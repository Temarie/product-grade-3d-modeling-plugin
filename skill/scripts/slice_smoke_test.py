#!/usr/bin/env python3
"""Slice a print file with a pinned PrusaSlicer profile and inspect the G-code."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import tempfile
from pathlib import Path

from toolchain_probe import probe_toolchain


def slice_smoke_test(
    model: str | Path,
    profile: str | Path,
    allowed_warnings: list[str] | tuple[str, ...] = (),
) -> dict:
    model_path = Path(model).resolve()
    profile_path = Path(profile).resolve()
    failures: list[str] = []
    slicer = probe_toolchain(["prusaslicer"])["tools"]["prusaslicer"]
    executable = slicer["path"]
    if executable is None or not slicer.get("healthy", True):
        return {"valid": False, "failures": ["prusaslicer_not_found"]}
    if not model_path.is_file():
        return {"valid": False, "failures": ["model_not_found"]}
    if not profile_path.is_file():
        return {"valid": False, "failures": ["profile_not_found"]}

    with tempfile.TemporaryDirectory(prefix="slice-smoke-") as directory:
        gcode = Path(directory) / "smoke.gcode"
        command = [
            executable,
            "--load",
            str(profile_path),
            "--export-gcode",
            "--output",
            str(gcode),
            str(model_path),
        ]
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=600,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            return {
                "valid": False,
                "command": command,
                "failures": [f"slicer_launch_failed:{error}"],
            }

        if completed.returncode != 0:
            failures.append("slicer_failed")
        if not gcode.is_file() or gcode.stat().st_size == 0:
            failures.append("gcode_not_created")
            layer_count = 0
            gcode_bytes = 0
        else:
            text = gcode.read_text(encoding="utf-8", errors="replace")
            layer_count = len(re.findall(r"^;LAYER_CHANGE", text, re.MULTILINE))
            if layer_count == 0:
                layer_count = len(re.findall(r"^; layer num/", text, re.MULTILINE))
            if layer_count == 0:
                failures.append("no_layers_detected")
            extrusion_moves = sum(
                float(value) > 0
                for value in re.findall(
                    r"^G(?:0|1)\b[^\n]*\bE(-?\d+(?:\.\d+)?)",
                    text,
                    re.MULTILINE,
                )
            )
            if extrusion_moves == 0:
                failures.append("no_extrusion_moves_detected")
            gcode_bytes = gcode.stat().st_size
        combined_log = f"{completed.stdout}\n{completed.stderr}".lower()
        normalized_allowed = {warning.strip().lower() for warning in allowed_warnings}
        for marker in (
            "nothing to print",
            "outside the print area",
            "empty object",
            "fatal error",
            "floating bridge anchors",
            "loose extrusions",
            "long bridging extrusions",
        ):
            if marker in combined_log and marker not in normalized_allowed:
                failures.append(f"slicer_log_blocker:{marker.replace(' ', '_')}")
        if not gcode.is_file() or gcode.stat().st_size == 0:
            extrusion_moves = 0

    return {
        "valid": not failures,
        "model": str(model_path),
        "profile": str(profile_path),
        "command": command,
        "returncode": completed.returncode,
        "gcode_bytes": gcode_bytes,
        "layers": layer_count,
        "extrusion_moves": extrusion_moves,
        "failures": failures,
        "stdout": completed.stdout[-4000:],
        "stderr": completed.stderr[-4000:],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a slicer smoke test.")
    parser.add_argument("model", type=Path)
    parser.add_argument("profile", type=Path)
    parser.add_argument("--output", type=Path)
    arguments = parser.parse_args()
    report = slice_smoke_test(arguments.model, arguments.profile)
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if arguments.output:
        arguments.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    raise SystemExit(0 if report["valid"] else 1)


if __name__ == "__main__":
    main()
