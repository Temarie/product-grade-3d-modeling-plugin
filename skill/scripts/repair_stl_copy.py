#!/usr/bin/env python3
"""Create a review-only repaired STL copy; never overwrite the source."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import subprocess
import tempfile
from pathlib import Path

from mesh_audit import audit_stl
from toolchain_probe import probe_toolchain


MODES = {
    "normals": ["--normal-directions", "--normal-values"],
    "nearby": ["--nearby", "--normal-directions", "--normal-values"],
    "remove-unconnected": [
        "--remove-unconnected",
        "--normal-directions",
        "--normal-values",
    ],
    "fill-holes": ["--fill-holes", "--normal-directions", "--normal-values"],
}


def repair_stl_copy(
    source: str | Path,
    output: str | Path,
    mode: str,
    source_revision: str | None = None,
    output_revision: str | None = None,
    max_dimension_change_mm: float = 0.1,
    max_volume_change_percent: float = 1.0,
    max_facet_change_percent: float = 5.0,
    expected_components: int | None = None,
) -> dict:
    source_path = Path(source).resolve()
    requested_output = Path(output).expanduser()
    if requested_output.is_symlink() or requested_output.parent.is_symlink():
        return {"valid": False, "failures": ["output_symlink_forbidden"]}
    output_path = requested_output.resolve()
    failures: list[str] = []
    if source_path == output_path:
        return {"valid": False, "failures": ["source_overwrite_forbidden"]}
    if (
        not isinstance(source_revision, str)
        or not source_revision.strip()
        or not isinstance(output_revision, str)
        or not output_revision.strip()
        or source_revision == output_revision
    ):
        return {"valid": False, "failures": ["repair_revision_contract_invalid"]}
    thresholds = (
        max_dimension_change_mm,
        max_volume_change_percent,
        max_facet_change_percent,
    )
    if not all(math.isfinite(value) and value >= 0 for value in thresholds):
        return {"valid": False, "failures": ["repair_threshold_invalid"]}
    if mode not in MODES:
        return {"valid": False, "failures": ["unsupported_repair_mode"]}
    if not source_path.is_file():
        return {"valid": False, "failures": ["source_not_found"]}
    admesh = probe_toolchain(["admesh"])["tools"]["admesh"]
    executable = admesh["path"]
    if executable is None or not admesh.get("healthy", True):
        return {"valid": False, "failures": ["admesh_not_found"]}

    before = audit_stl(source_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{output_path.stem}-",
        suffix=output_path.suffix or ".stl",
        dir=output_path.parent,
    )
    os.close(descriptor)
    temporary_output = Path(temporary_name)
    temporary_output.unlink(missing_ok=True)
    command = [
        executable,
        *MODES[mode],
        f"--write-binary-stl={temporary_output}",
        str(source_path),
    ]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        temporary_output.unlink(missing_ok=True)
        return {
            "valid": False,
            "source": str(source_path),
            "output": str(output_path),
            "mode": mode,
            "command": command,
            "failures": [f"admesh_launch_failed:{error}"],
        }
    if completed.returncode != 0:
        failures.append("admesh_repair_failed")
    if not temporary_output.is_file():
        failures.append("repair_output_missing")
        after = None
    else:
        after = audit_stl(temporary_output)
        if not after["valid"]:
            failures.extend(f"repaired_mesh:{item}" for item in after["failures"])
        if expected_components is not None and after.get("mesh", {}).get(
            "components"
        ) != expected_components:
            failures.append("repair_component_count_mismatch")
        if before.get("mesh") and after.get("mesh"):
            dimension_delta = max(
                abs(
                    after["mesh"]["dimensions_mm"][index]
                    - before["mesh"]["dimensions_mm"][index]
                )
                for index in range(3)
            )
            if dimension_delta > max_dimension_change_mm:
                failures.append("repair_dimension_change_exceeded")
            before_volume = before["mesh"]["volume_mm3"]
            volume_change = (
                0.0
                if before_volume == 0
                else abs(after["mesh"]["volume_mm3"] - before_volume)
                / before_volume
                * 100.0
            )
            if volume_change > max_volume_change_percent:
                failures.append("repair_volume_change_exceeded")
            before_facets = before["mesh"]["facets"]
            facet_change = (
                0.0
                if before_facets == 0
                else abs(after["mesh"]["facets"] - before_facets)
                / before_facets
                * 100.0
            )
            if facet_change > max_facet_change_percent:
                failures.append("repair_facet_change_exceeded")
    if failures:
        temporary_output.unlink(missing_ok=True)
    else:
        temporary_output.replace(output_path)

    changes = {}
    if after and before.get("mesh"):
        for key in (
            "facets",
            "components",
            "boundary_edges",
            "non_manifold_edges",
            "degenerate_faces",
            "duplicate_faces",
            "volume_mm3",
            "dimensions_mm",
        ):
            changes[key] = {
                "before": before["mesh"].get(key),
                "after": after["mesh"].get(key),
            }

    return {
        "valid": not failures,
        "review_required": True,
        "acceptance": "NEVER_AUTO_ACCEPT",
        "source": str(source_path),
        "output": str(output_path),
        "source_revision": source_revision,
        "output_revision": output_revision,
        "source_sha256": _sha256(source_path),
        "output_sha256": (
            _sha256(output_path)
            if not failures and output_path.is_file()
            else None
        ),
        "mode": mode,
        "thresholds": {
            "max_dimension_change_mm": max_dimension_change_mm,
            "max_volume_change_percent": max_volume_change_percent,
            "max_facet_change_percent": max_facet_change_percent,
            "expected_components": expected_components,
        },
        "command": command,
        "failures": failures,
        "before": before,
        "after": after,
        "changes": changes,
        "stdout": completed.stdout[-4000:],
        "stderr": completed.stderr[-4000:],
    }


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Repair an STL copy and produce a before/after audit."
    )
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--mode", choices=sorted(MODES), required=True)
    parser.add_argument("--source-revision", required=True)
    parser.add_argument("--output-revision", required=True)
    parser.add_argument("--max-dimension-change-mm", type=float, default=0.1)
    parser.add_argument("--max-volume-change-percent", type=float, default=1.0)
    parser.add_argument("--max-facet-change-percent", type=float, default=5.0)
    parser.add_argument("--expected-components", type=int)
    parser.add_argument("--report", type=Path)
    arguments = parser.parse_args()
    report = repair_stl_copy(
        arguments.source,
        arguments.output,
        arguments.mode,
        source_revision=arguments.source_revision,
        output_revision=arguments.output_revision,
        max_dimension_change_mm=arguments.max_dimension_change_mm,
        max_volume_change_percent=arguments.max_volume_change_percent,
        max_facet_change_percent=arguments.max_facet_change_percent,
        expected_components=arguments.expected_components,
    )
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if arguments.report:
        arguments.report.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    raise SystemExit(0 if report["valid"] else 1)


if __name__ == "__main__":
    main()
