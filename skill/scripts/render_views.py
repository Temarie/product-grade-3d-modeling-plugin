#!/usr/bin/env python3
"""Render four deterministic inspection views through Blender."""

from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

from toolchain_probe import probe_toolchain


def _expected_images(output: Path) -> list[Path]:
    return [output / f"{name}.png" for name in ("front", "right", "top", "isometric")]


def _render_with_blender(
    model_path: Path,
    output: Path,
    executable: str,
) -> dict:
    helper = Path(__file__).with_name("blender_render_views.py")
    command = [
        executable,
        "--background",
        "--python",
        str(helper),
        "--",
        str(model_path),
        str(output),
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
            "renderer": "blender",
            "command": command,
            "failures": [f"blender_launch_failed:{error}"],
        }
    failures: list[str] = []
    if completed.returncode != 0:
        failures.append("blender_render_failed")
    expected = _expected_images(output)
    for image in expected:
        if not image.is_file() or image.stat().st_size == 0:
            failures.append(f"render_missing:{image.name}")

    return {
        "valid": not failures,
        "renderer": "blender",
        "model": str(model_path),
        "output_directory": str(output),
        "images": [str(path) for path in expected],
        "command": command,
        "returncode": completed.returncode,
        "failures": failures,
        "stdout": completed.stdout[-4000:],
        "stderr": completed.stderr[-4000:],
    }


def _scad_string(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _render_with_openscad(
    model_path: Path,
    output: Path,
    executable: str,
) -> dict:
    views = {
        "front": "0,0,0,90,0,0,100",
        "right": "0,0,0,90,0,90,100",
        "top": "0,0,0,0,0,0,100",
        "isometric": "0,0,0,55,0,45,100",
    }
    failures: list[str] = []
    commands: list[list[str]] = []
    logs: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="openscad-render-") as directory:
        wrapper = Path(directory) / "model.scad"
        wrapper.write_text(
            f'color([0.80, 0.32, 0.08]) import("{_scad_string(str(model_path))}");\n',
            encoding="utf-8",
        )
        for name, camera in views.items():
            image = output / f"{name}.png"
            command = [
                executable,
                "--render",
                "--autocenter",
                "--viewall",
                "--projection",
                "ortho",
                "--imgsize",
                "1200,1200",
                "--camera",
                camera,
                "-o",
                str(image),
                str(wrapper),
            ]
            commands.append(command)
            try:
                completed = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    timeout=300,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired) as error:
                failures.append(f"openscad_render_launch_failed:{name}:{error}")
                continue
            logs.append(
                {
                    "view": name,
                    "returncode": completed.returncode,
                    "stdout": completed.stdout[-2000:],
                    "stderr": completed.stderr[-2000:],
                }
            )
            if completed.returncode != 0:
                failures.append(f"openscad_render_failed:{name}")
            if not image.is_file() or image.stat().st_size == 0:
                failures.append(f"render_missing:{image.name}")
    return {
        "valid": not failures,
        "renderer": "openscad",
        "model": str(model_path),
        "output_directory": str(output),
        "images": [str(path) for path in _expected_images(output)],
        "commands": commands,
        "failures": failures,
        "logs": logs,
    }


def render_views(model: str | Path, output_directory: str | Path) -> dict:
    model_path = Path(model).resolve()
    output = Path(output_directory).resolve()
    if not model_path.is_file():
        return {"valid": False, "failures": ["model_not_found"]}
    output.mkdir(parents=True, exist_ok=True)
    for image in _expected_images(output):
        image.unlink(missing_ok=True)

    toolchain = probe_toolchain(["blender", "openscad"])["tools"]
    attempts: list[dict] = []
    blender_tool = toolchain["blender"]
    blender = blender_tool["path"]
    if blender and blender_tool.get("healthy", True):
        result = _render_with_blender(model_path, output, blender)
        attempts.append(result)
        if result["valid"]:
            return {**result, "attempts": attempts}

    openscad_tool = toolchain["openscad"]
    openscad = openscad_tool["path"]
    if (
        openscad
        and openscad_tool.get("healthy", True)
        and model_path.suffix.lower() in {".stl", ".off", ".3mf", ".amf"}
    ):
        for image in _expected_images(output):
            image.unlink(missing_ok=True)
        result = _render_with_openscad(model_path, output, openscad)
        attempts.append(result)
        if result["valid"]:
            return {
                **result,
                "warnings": ["primary_renderer_failed"] if len(attempts) > 1 else [],
                "attempts": attempts,
            }

    failures = ["no_healthy_renderer"]
    for attempt in attempts:
        failures.extend(
            f"{attempt.get('renderer', 'unknown')}:{failure}"
            for failure in attempt.get("failures", [])
        )
    return {
        "valid": False,
        "model": str(model_path),
        "output_directory": str(output),
        "images": [str(path) for path in _expected_images(output)],
        "failures": failures,
        "attempts": attempts,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Render model inspection views.")
    parser.add_argument("model", type=Path)
    parser.add_argument("output_directory", type=Path)
    parser.add_argument("--report", type=Path)
    arguments = parser.parse_args()
    report = render_views(arguments.model, arguments.output_directory)
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if arguments.report:
        arguments.report.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    raise SystemExit(0 if report["valid"] else 1)


if __name__ == "__main__":
    main()
