#!/usr/bin/env python3
"""Discover local CAD, mesh, and slicing tools without modifying the machine."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
from pathlib import Path


TOOLS = {
    "openscad": {
        "commands": ["openscad"],
        "paths": ["/Applications/OpenSCAD.app/Contents/MacOS/OpenSCAD"],
        "version_args": ["--version"],
        "identity_tokens": ["openscad"],
        "accepted_exit_codes": [0],
    },
    "freecadcmd": {
        "commands": ["freecadcmd", "FreeCADCmd"],
        "paths": [
            "/Applications/FreeCAD.app/Contents/Resources/bin/freecadcmd",
            "/Applications/FreeCAD.app/Contents/MacOS/FreeCADCmd",
        ],
        "version_args": ["--version"],
        "identity_tokens": ["freecad"],
        "accepted_exit_codes": [0],
    },
    "blender": {
        "commands": ["blender"],
        "paths": ["/Applications/Blender.app/Contents/MacOS/Blender"],
        "version_args": ["--version"],
        "identity_tokens": ["blender"],
        "accepted_exit_codes": [0],
    },
    "prusaslicer": {
        "commands": ["prusa-slicer", "PrusaSlicer"],
        "paths": ["/Applications/PrusaSlicer.app/Contents/MacOS/PrusaSlicer"],
        "version_args": ["--version"],
        "identity_tokens": ["prusaslicer"],
        "accepted_exit_codes": [0, 1],
    },
    "admesh": {
        "commands": ["admesh"],
        "paths": [],
        "version_args": ["--version"],
        "identity_tokens": ["admesh"],
        "accepted_exit_codes": [0],
    },
    "assimp": {
        "commands": ["assimp"],
        "paths": [],
        "version_args": ["version"],
        "identity_tokens": ["assimp"],
        "accepted_exit_codes": [0],
    },
}

TRUSTED_INSTALL_ROOTS = tuple(
    Path(value).resolve()
    for value in (
        "/Applications",
        "/usr/bin",
        "/usr/local/bin",
        "/opt/homebrew/bin",
        "/opt/homebrew/Cellar",
        "/opt/homebrew/Caskroom",
        "/opt/local/bin",
    )
)


def _resolve_tool(definition: dict) -> str | None:
    for candidate in definition["paths"]:
        if _trusted_executable(candidate):
            return str(Path(candidate).resolve())
    for command in definition["commands"]:
        resolved = shutil.which(command)
        if resolved and _trusted_executable(resolved):
            return str(Path(resolved).resolve())
    return None


def _trusted_executable(value: str) -> bool:
    try:
        path = Path(value).resolve(strict=True)
        mode = path.stat().st_mode
    except OSError:
        return False
    within_trusted_root = any(
        path == root or root in path.parents for root in TRUSTED_INSTALL_ROOTS
    )
    return (
        path.is_file()
        and os.access(path, os.X_OK)
        and mode & 0o022 == 0
        and within_trusted_root
    )


def _version(
    executable: str,
    arguments: list[str],
    accepted_exit_codes: list[int] | tuple[int, ...] = (0,),
    identity_tokens: list[str] | tuple[str, ...] = (),
) -> tuple[bool, str, str]:
    try:
        completed = subprocess.run(
            [executable, *arguments],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False, "", "launch_failed"
    output = "\n".join(
        value.strip() for value in (completed.stdout, completed.stderr) if value.strip()
    )
    first_line = output.splitlines()[0][:300] if output else ""
    identity_valid = bool(output) and all(
        token.lower() in output.lower() for token in identity_tokens
    )
    healthy = completed.returncode in accepted_exit_codes and identity_valid
    if completed.returncode not in accepted_exit_codes:
        failure = f"exit_{completed.returncode}"
    elif not identity_valid:
        failure = "identity_mismatch"
    else:
        failure = ""
    return healthy, first_line, failure


def probe_toolchain(requested: list[str] | tuple[str, ...] | None = None) -> dict:
    tools: dict[str, dict] = {}
    selected = set(requested) if requested is not None else set(TOOLS)
    unknown = sorted(selected - set(TOOLS))
    for name, definition in TOOLS.items():
        if name not in selected:
            continue
        executable = _resolve_tool(definition)
        healthy = False
        version = ""
        failure = "not_found"
        if executable:
            healthy, version, failure = _version(
                executable,
                definition["version_args"],
                definition.get("accepted_exit_codes", [0]),
                definition.get("identity_tokens", []),
            )
        tools[name] = {
            "available": executable is not None,
            "healthy": healthy,
            "path": executable,
            "version": version,
            "failure": failure,
        }
    return {
        "valid": not unknown,
        "failures": [f"unknown_tool:{name}" for name in unknown],
        "available_count": sum(tool["available"] for tool in tools.values()),
        "healthy_count": sum(tool["healthy"] for tool in tools.values()),
        "tools": tools,
    }


def main() -> None:  # pragma: no cover - CLI wrapper
    parser = argparse.ArgumentParser(description="Probe the local 3D toolchain.")
    parser.add_argument("--output", type=Path)
    arguments = parser.parse_args()
    report = probe_toolchain()
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if arguments.output:
        arguments.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)


if __name__ == "__main__":  # pragma: no cover
    main()
