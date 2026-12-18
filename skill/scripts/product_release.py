#!/usr/bin/env python3
"""Run repeated release gates, independent reopen checks, and safe packaging."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import subprocess
import tempfile
from copy import deepcopy
from pathlib import Path

from artifact_validation import validate_artifact
from independent_open_check import independent_open_check
from mesh_audit import audit_stl
from openscad_export import export_openscad
from package_release import (
    build_release,
    extract_release,
    public_key_fingerprint,
    validate_release,
)
from release_gate import run_release_gate
from slice_smoke_test import slice_smoke_test
from toolchain_probe import probe_toolchain


def _stable_gate_view(report: dict) -> dict:
    stable = deepcopy(report)
    stable.pop("specification", None)
    for part in stable.get("parts", []):
        audit = part.get("audit", {})
        audit.pop("path", None)
    return stable


def _stable_validation_view(value):
    volatile = {
        "path",
        "source",
        "output",
        "archive",
        "report",
        "command",
        "commands",
        "stdout",
        "stderr",
        "output_tail",
        "generated_at_utc",
    }
    if isinstance(value, dict):
        return {
            key: _stable_validation_view(item)
            for key, item in value.items()
            if key not in volatile
        }
    if isinstance(value, list):
        return [_stable_validation_view(item) for item in value]
    return value


def _safe_relative(value: str) -> bool:
    path = Path(value)
    return (
        bool(value)
        and not path.is_absolute()
        and ".." not in path.parts
        and "\x00" not in value
    )


def _delivery_file(delivery: Path, relative: str) -> Path | None:
    try:
        root = delivery.resolve()
    except OSError:
        return None
    candidate = root / relative
    if candidate.is_symlink():
        return None
    try:
        resolved = candidate.resolve()
    except OSError:
        return None
    if root not in resolved.parents or not resolved.is_file():
        return None
    return resolved


def _public_report(value, root: Path):
    if isinstance(value, dict):
        return {
            key: _public_report(item, root)
            for key, item in value.items()
            if key not in {"command", "commands", "stdout", "stderr", "output_tail"}
        }
    if isinstance(value, list):
        return [_public_report(item, root) for item in value]
    if isinstance(value, str):
        try:
            path = Path(value)
            if path.is_absolute():
                try:
                    return path.resolve().relative_to(root).as_posix()
                except ValueError:
                    return f"<external>/{path.name}"
        except (OSError, ValueError):
            return value
    return value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json_atomic(path: Path, payload: dict, root: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.stem}-",
        suffix=path.suffix or ".json",
        dir=path.parent,
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        temporary.write_text(
            json.dumps(
                _public_report(payload, root),
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _validate_manual_reviews(
    delivery: Path,
    specification: dict,
) -> tuple[list[dict], list[str]]:
    required_reviews = {
        "requirements",
        "master_model",
        "assembly",
        "dfm",
        "drawings",
        "visual",
    }
    digital = specification.get("digital_validation")
    failures: list[str] = []
    reports: list[dict] = []
    if not isinstance(digital, dict):
        return reports, ["digital_validation_contract_missing"]
    reviews = digital.get("reviews")
    if not isinstance(reviews, dict):
        return reports, ["digital_validation_reviews_missing"]
    gate_extensions = {
        "requirements": {".json", ".md", ".txt", ".pdf", ".png", ".jpg", ".jpeg"},
        "master_model": {
            ".scad",
            ".fcstd",
            ".blend",
            ".step",
            ".stp",
            ".f3d",
            ".sldprt",
            ".ipt",
            ".3dm",
        },
        "assembly": {".pdf", ".png", ".jpg", ".jpeg", ".svg"},
        "dfm": {".json", ".md", ".txt", ".pdf", ".png", ".jpg", ".jpeg"},
        "drawings": {".pdf", ".dxf", ".svg", ".png"},
        "visual": {".png", ".jpg", ".jpeg"},
    }
    gate_checks = {
        "requirements": {
            "evidence_resolved",
            "units_confirmed",
            "critical_dimensions_confirmed",
            "interfaces_confirmed",
        },
        "master_model": {
            "editable_source_opened",
            "source_rebuilt",
            "export_scope_confirmed",
        },
        "assembly": {
            "sequence_complete",
            "insertion_paths_checked",
            "service_access_checked",
        },
        "dfm": {
            "process_constraints_checked",
            "minimum_features_checked",
            "manufacturing_orientation_checked",
        },
        "drawings": {
            "dimensions_present",
            "tolerances_present",
            "revision_present",
            "material_finish_present",
        },
        "visual": {
            "orthographic_views_present",
            "reference_comparison_complete",
            "openings_and_seams_checked",
        },
    }
    for name in sorted(required_reviews):
        relative = reviews.get(name)
        if not isinstance(relative, str) or not _safe_relative(relative):
            failures.append(f"review_evidence_invalid:{name}")
            continue
        path = _delivery_file(delivery, relative)
        if path is None:
            failures.append(f"review_evidence_missing:{name}:{relative}")
            continue
        try:
            evidence = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            failures.append(f"review_evidence_unreadable:{name}:{relative}")
            continue
        if (
            not isinstance(evidence, dict)
            or evidence.get("schema_version") != 1
            or evidence.get("project_name") != specification.get("project_name")
            or evidence.get("gate") != name
            or evidence.get("status") != "passed"
            or not isinstance(evidence.get("reviewer"), str)
            or not evidence["reviewer"].strip()
            or not isinstance(evidence.get("reviewed_at"), str)
            or not evidence["reviewed_at"].strip()
            or not isinstance(evidence.get("revision"), str)
            or evidence.get("revision") != specification.get("revision")
        ):
            failures.append(f"review_evidence_schema_invalid:{name}:{relative}")
            continue
        artifacts = evidence.get("artifacts")
        if not isinstance(artifacts, list) or not artifacts:
            failures.append(f"review_artifacts_missing:{name}:{relative}")
            continue
        artifact_failure = False
        appropriate_artifact = False
        artifact_reports: list[dict] = []
        for artifact in artifacts:
            if (
                not isinstance(artifact, dict)
                or not isinstance(artifact.get("path"), str)
                or not _safe_relative(artifact["path"])
                or not isinstance(artifact.get("sha256"), str)
            ):
                artifact_failure = True
                break
            artifact_path = _delivery_file(delivery, artifact["path"])
            if artifact_path is None:
                artifact_failure = True
                break
            if artifact_path.suffix.lower() in gate_extensions[name]:
                appropriate_artifact = True
                artifact_report = validate_artifact(artifact_path)
                artifact_reports.append(artifact_report)
                if not artifact_report["valid"]:
                    artifact_failure = True
                    break
            if (
                _sha256(artifact_path) != artifact["sha256"]
            ):
                artifact_failure = True
                break
        if artifact_failure:
            failures.append(f"review_artifact_hash_mismatch:{name}:{relative}")
            continue
        if not appropriate_artifact:
            failures.append(f"review_artifact_type_invalid:{name}:{relative}")
            continue
        checks = evidence.get("checks")
        if (
            not isinstance(checks, dict)
            or any(checks.get(check) is not True for check in gate_checks[name])
        ):
            failures.append(f"review_checks_incomplete:{name}:{relative}")
            continue
        findings = evidence.get("findings")
        if not isinstance(findings, list) or any(
            not isinstance(finding, dict)
            or finding.get("status") not in {"resolved", "accepted_with_rationale"}
            for finding in findings
        ):
            failures.append(f"review_findings_invalid:{name}:{relative}")
            continue
        reports.append(
            {
                "gate": name,
                "path": relative,
                "evidence": evidence,
                "artifact_reports": artifact_reports,
            }
        )
    return reports, failures


def _product_contract_failures(specification: dict) -> list[str]:
    failures: list[str] = []
    design = specification.get("design_intent")
    if not isinstance(design, dict):
        failures.append("product_contract_section_missing:design_intent")
    else:
        for field in (
            "product_summary",
            "primary_user",
            "manufacturing_process",
            "material",
        ):
            if not isinstance(design.get(field), str) or not design[field].strip():
                failures.append(f"design_intent_field_missing:{field}")
        for field in (
            "appearance_requirements",
            "functional_requirements",
            "physical_test_requirements",
        ):
            if not isinstance(design.get(field), list) or not design[field]:
                failures.append(f"design_intent_list_empty:{field}")

    evidence = specification.get("evidence")
    evidence_types: dict[str, str] = {}
    if not isinstance(evidence, list) or not evidence:
        failures.append("product_contract_section_empty:evidence")
        evidence_ids: set[str] = set()
    else:
        evidence_ids = set()
        for index, item in enumerate(evidence):
            if not isinstance(item, dict):
                failures.append(f"evidence_invalid:{index}")
                continue
            evidence_id = item.get("id")
            if not isinstance(evidence_id, str) or not evidence_id.strip():
                failures.append(f"evidence_id_missing:{index}")
                continue
            if evidence_id in evidence_ids:
                failures.append(f"evidence_id_duplicate:{evidence_id}")
            evidence_ids.add(evidence_id)
            evidence_types[evidence_id] = str(item.get("type", "")).strip().lower()
            for field in ("type", "source", "claim", "confidence"):
                if not isinstance(item.get(field), str) or not item[field].strip():
                    failures.append(f"evidence_field_missing:{evidence_id}:{field}")

    dimensions = specification.get("critical_dimensions")
    if not isinstance(dimensions, list) or not dimensions:
        failures.append("product_contract_section_empty:critical_dimensions")
    else:
        dimension_ids: set[str] = set()
        for index, item in enumerate(dimensions):
            if not isinstance(item, dict):
                failures.append(f"critical_dimension_invalid:{index}")
                continue
            dimension_id = item.get("id")
            if not isinstance(dimension_id, str) or not dimension_id.strip():
                failures.append(f"critical_dimension_id_missing:{index}")
                continue
            if dimension_id in dimension_ids:
                failures.append(f"critical_dimension_id_duplicate:{dimension_id}")
            dimension_ids.add(dimension_id)
            for field in (
                "description",
                "verification_method",
            ):
                if not isinstance(item.get(field), str) or not item[field].strip():
                    failures.append(
                        f"critical_dimension_field_missing:{dimension_id}:{field}"
                    )
            try:
                values = [
                    float(item["nominal_mm"]),
                    float(item["tolerance_plus_mm"]),
                    float(item["tolerance_minus_mm"]),
                ]
            except (KeyError, TypeError, ValueError):
                failures.append(f"critical_dimension_values_invalid:{dimension_id}")
            else:
                if not all(math.isfinite(value) and value >= 0 for value in values):
                    failures.append(f"critical_dimension_values_invalid:{dimension_id}")
            linked = item.get("evidence_ids")
            if (
                not isinstance(linked, list)
                or not linked
                or any(value not in evidence_ids for value in linked)
            ):
                failures.append(
                    f"critical_dimension_evidence_invalid:{dimension_id}"
                )
            elif any(
                evidence_types.get(value) not in {"measured", "manufacturer", "derived"}
                for value in linked
            ):
                failures.append(
                    f"critical_dimension_untrusted_evidence:{dimension_id}"
                )

    interfaces = specification.get("interfaces")
    if not isinstance(interfaces, list) or not interfaces:
        failures.append("product_contract_section_empty:interfaces")
    else:
        for index, item in enumerate(interfaces):
            if not isinstance(item, dict):
                failures.append(f"interface_invalid:{index}")
                continue
            interface_id = item.get("id", index)
            for field in ("id", "description", "assembly_direction", "service_access"):
                if not isinstance(item.get(field), str) or not item[field].strip():
                    failures.append(f"interface_field_missing:{interface_id}:{field}")

    assembly = specification.get("assembly")
    if not isinstance(assembly, dict):
        failures.append("product_contract_section_missing:assembly")
    elif not isinstance(assembly.get("applicable"), bool):
        failures.append("assembly_applicability_missing")
    elif assembly["applicable"]:
        if not isinstance(assembly.get("sequence"), list) or not assembly["sequence"]:
            failures.append("assembly_sequence_empty")
    elif not isinstance(assembly.get("not_applicable_rationale"), str) or not assembly[
        "not_applicable_rationale"
    ].strip():
        failures.append("assembly_not_applicable_rationale_missing")

    parts = specification.get("parts")
    if isinstance(parts, list):
        for index, part in enumerate(parts):
            if not isinstance(part, dict):
                continue
            path = part.get("path", index)
            if not isinstance(part.get("role"), str) or not part["role"].strip():
                failures.append(f"part_role_missing:{path}")
            if not isinstance(part.get("expected_dimensions_mm"), list):
                failures.append(f"part_dimensions_contract_missing:{path}")
            if (
                not isinstance(part.get("expected_components"), int)
                or isinstance(part.get("expected_components"), bool)
                or part["expected_components"] <= 0
            ):
                failures.append(f"part_component_contract_missing:{path}")
    return failures


def _release_geometry_contract_failures(
    delivery: Path,
    specification: dict,
) -> list[str]:
    geometry_extensions = {
        ".stl", ".3mf", ".step", ".stp", ".obj", ".gltf", ".glb", ".brep", ".brp"
    }
    declared = {
        part.get("path")
        for part in specification.get("parts", [])
        if isinstance(part, dict) and isinstance(part.get("path"), str)
    }
    actual = {
        path.relative_to(delivery).as_posix()
        for path in delivery.rglob("*")
        if path.is_file()
        and not path.is_symlink()
        and path.suffix.lower() in geometry_extensions
    }
    failures = [
        f"uncontracted_release_geometry:{relative}"
        for relative in sorted(actual - declared)
    ]
    rebuild_outputs = {
        item.get("released_output")
        for item in specification.get("digital_validation", {}).get(
            "source_rebuilds", []
        )
        if isinstance(item, dict) and isinstance(item.get("released_output"), str)
    }
    for relative in sorted(declared):
        if relative not in rebuild_outputs:
            failures.append(f"part_missing_source_rebuild:{relative}")
    return failures


def _run_source_rebuilds(
    delivery: Path,
    specification: dict,
) -> tuple[list[dict], list[str]]:
    digital = specification.get("digital_validation", {})
    rebuilds = digital.get("source_rebuilds", [])
    failures: list[str] = []
    reports: list[dict] = []
    if not isinstance(rebuilds, list) or not rebuilds:
        return reports, ["source_rebuild_contract_missing"]
    with tempfile.TemporaryDirectory(prefix="source-rebuild-") as directory:
        for index, rebuild in enumerate(rebuilds):
            if not isinstance(rebuild, dict):
                failures.append(f"source_rebuild_invalid:{index}")
                continue
            source = rebuild.get("source")
            released = rebuild.get("released_output")
            if not all(isinstance(value, str) and _safe_relative(value) for value in (source, released)):
                failures.append(f"source_rebuild_path_invalid:{index}")
                continue
            source_path = _delivery_file(delivery, source)
            released_path = _delivery_file(delivery, released)
            if source_path is None or released_path is None:
                failures.append(f"source_rebuild_input_missing:{index}")
                continue
            mode = rebuild.get("mode", "openscad")
            if mode == "openscad":
                if (
                    source_path.suffix.lower() != ".scad"
                    or released_path.suffix.lower() != ".stl"
                ):
                    failures.append(f"source_rebuild_unsupported:{index}")
                    continue
                rebuilt = Path(directory) / f"rebuild-{index}.stl"
                report = export_openscad(
                    source_path,
                    rebuilt,
                    definitions=[
                        str(value) for value in rebuild.get("definitions", [])
                    ],
                )
                if not report["valid"]:
                    failures.extend(
                        f"source_rebuild_failed:{index}:{failure}"
                        for failure in report["failures"]
                    )
                else:
                    released_audit = audit_stl(released_path)
                    rebuilt_audit = audit_stl(rebuilt)
                    if released_audit.get("mesh") != rebuilt_audit.get("mesh"):
                        failures.append(f"source_rebuild_geometry_differs:{index}")
                    report["released_audit"] = released_audit
                    report["rebuilt_audit"] = rebuilt_audit
            elif mode in {"blender", "freecad"}:
                if mode == "blender":
                    tool_name = "blender"
                    expected_source = ".blend"
                    expected_output = ".stl"
                    rebuilt = Path(directory) / f"rebuild-{index}.stl"
                    helper = Path(__file__).with_name("blender_rebuild_export.py")
                    tool = probe_toolchain([tool_name])["tools"][tool_name]
                    command = [
                        tool.get("path"),
                        "--background",
                        str(source_path),
                        "--python",
                        str(helper),
                        "--",
                        str(rebuilt),
                    ]
                else:
                    tool_name = "freecadcmd"
                    expected_source = ".fcstd"
                    expected_output = ".step"
                    rebuilt = Path(directory) / f"rebuild-{index}.step"
                    helper = Path(__file__).with_name("freecad_rebuild_export.py")
                    tool = probe_toolchain([tool_name])["tools"][tool_name]
                    command = [
                        tool.get("path"),
                        str(helper),
                        "--pass",
                        str(source_path),
                        str(rebuilt),
                    ]
                if (
                    source_path.suffix.lower() != expected_source
                    or released_path.suffix.lower()
                    not in {expected_output, ".stp" if expected_output == ".step" else expected_output}
                ):
                    failures.append(f"source_rebuild_unsupported:{index}")
                    continue
                if not tool.get("healthy") or not tool.get("path"):
                    failures.append(f"source_rebuild_tool_unavailable:{index}:{tool_name}")
                    continue
                try:
                    completed = subprocess.run(
                        command,
                        capture_output=True,
                        text=True,
                        timeout=300,
                        check=False,
                    )
                except (OSError, subprocess.TimeoutExpired):
                    failures.append(f"source_rebuild_launch_failed:{index}")
                    continue
                report = {
                    "mode": mode,
                    "returncode": completed.returncode,
                    "rebuilt_output": str(rebuilt),
                }
                if completed.returncode != 0 or not rebuilt.is_file():
                    failures.append(f"source_rebuild_failed:{index}")
                    reports.append(report)
                    continue
                if mode == "blender":
                    released_audit = audit_stl(released_path)
                    rebuilt_audit = audit_stl(rebuilt)
                    released_geometry = released_audit.get("mesh", {})
                    rebuilt_geometry = rebuilt_audit.get("mesh", {})
                else:
                    released_audit = independent_open_check(
                        released_path,
                        require_two_readers=False,
                    )
                    rebuilt_audit = independent_open_check(
                        rebuilt,
                        require_two_readers=False,
                    )
                    released_geometry = {
                        "dimensions_mm": released_audit.get("dimensions_mm"),
                        "components": released_audit.get("components"),
                    }
                    rebuilt_geometry = {
                        "dimensions_mm": rebuilt_audit.get("dimensions_mm"),
                        "components": rebuilt_audit.get("components"),
                    }
                report["released_audit"] = released_audit
                report["rebuilt_audit"] = rebuilt_audit
                if not released_audit.get("valid") or not rebuilt_audit.get("valid"):
                    failures.append(f"source_rebuild_audit_failed:{index}")
                else:
                    tolerance = float(rebuild.get("dimension_tolerance_mm", 0.05))
                    released_dimensions = released_geometry.get("dimensions_mm")
                    rebuilt_dimensions = rebuilt_geometry.get("dimensions_mm")
                    if (
                        not isinstance(released_dimensions, list)
                        or not isinstance(rebuilt_dimensions, list)
                        or any(
                            abs(released_dimensions[axis] - rebuilt_dimensions[axis])
                            > tolerance
                            for axis in range(3)
                        )
                    ):
                        failures.append(f"source_rebuild_geometry_differs:{index}")
                    if released_geometry.get("components") != rebuilt_geometry.get(
                        "components"
                    ):
                        failures.append(f"source_rebuild_component_differs:{index}")
            else:
                failures.append(f"source_rebuild_mode_invalid:{index}")
                continue
            reports.append(report)
    return reports, failures


def _run_independent_readers(
    delivery: Path,
    specification: dict,
) -> tuple[list[dict], list[str]]:
    reports: list[dict] = []
    failures: list[str] = []
    for contract in specification.get("parts", []):
        if not isinstance(contract, dict):
            continue
        relative = contract.get("path")
        if not isinstance(relative, str) or not _safe_relative(relative):
            continue
        try:
            minimum_readers = int(
                contract.get(
                    "minimum_independent_readers",
                    2,
                )
            )
        except (TypeError, ValueError):
            failures.append(f"invalid_minimum_independent_readers:{relative}")
            continue
        if minimum_readers <= 0:
            failures.append(f"invalid_minimum_independent_readers:{relative}")
            continue
        report = independent_open_check(
            delivery / relative,
            require_two_readers=minimum_readers >= 2,
            expected_dimensions_mm=contract.get("expected_dimensions_mm"),
            dimension_tolerance_mm=float(
                contract.get("dimension_tolerance_mm", 0.2)
            ),
            expected_components=contract.get("expected_components"),
        )
        reports.append({"part": relative, "report": report})
        if not report["valid"]:
            failures.extend(
                f"independent_open:{relative}:{failure}"
                for failure in report["failures"]
            )
        elif report["successful_readers"] < minimum_readers:
            failures.append(
                f"independent_reader_count:{relative}:"
                f"{report['successful_readers']}<{minimum_readers}"
            )
    return reports, failures


def _run_complete_pass(
    delivery: Path,
    spec_path: Path,
    specification: dict,
    trusted_physical_public_key: str | Path | None = None,
) -> dict:
    gate = run_release_gate(
        delivery,
        spec_path,
        trusted_physical_public_key=trusted_physical_public_key,
    )
    if not gate["valid"]:
        return {
            "valid": False,
            "failures": sorted(set(gate.get("failures", []))),
            "gate": gate,
            "independent_readers": [],
            "manual_reviews": [],
            "source_rebuilds": [],
            "slice_jobs": [],
        }
    readers, reader_failures = _run_independent_readers(delivery, specification)
    reviews, review_failures = _validate_manual_reviews(delivery, specification)
    rebuilds, rebuild_failures = _run_source_rebuilds(delivery, specification)
    slices, slice_failures = _run_slice_jobs(delivery, specification)
    failures = [
        *gate.get("failures", []),
        *reader_failures,
        *review_failures,
        *rebuild_failures,
        *slice_failures,
    ]
    return {
        "valid": gate["valid"] and not failures,
        "failures": sorted(set(failures)),
        "gate": gate,
        "independent_readers": readers,
        "manual_reviews": reviews,
        "source_rebuilds": rebuilds,
        "slice_jobs": slices,
    }


def _run_slice_jobs(
    delivery: Path,
    specification: dict,
) -> tuple[list[dict], list[str]]:
    process = (
        str(specification.get("design_intent", {}).get("manufacturing_process", ""))
        .strip()
        .lower()
    )
    additive = process in {"fdm", "fff", "sla", "msla", "dlp", "sls", "mjf"}
    jobs = specification.get("digital_validation", {}).get("slice_jobs", [])
    if not additive:
        return [], []
    if not isinstance(jobs, list) or not jobs:
        return [], ["slice_jobs_missing_for_additive_process"]
    reports: list[dict] = []
    failures: list[str] = []
    for index, job in enumerate(jobs):
        if not isinstance(job, dict):
            failures.append(f"slice_job_invalid:{index}")
            continue
        model = job.get("model")
        profile = job.get("profile")
        if not all(isinstance(value, str) and _safe_relative(value) for value in (model, profile)):
            failures.append(f"slice_job_path_invalid:{index}")
            continue
        model_path = _delivery_file(delivery, model)
        profile_path = _delivery_file(delivery, profile)
        if model_path is None or profile_path is None:
            failures.append(f"slice_job_input_missing:{index}")
            continue
        allowed_warnings = job.get("allowed_warnings", [])
        if not isinstance(allowed_warnings, list) or any(
            not isinstance(value, str) for value in allowed_warnings
        ):
            failures.append(f"slice_job_allowed_warnings_invalid:{index}")
            continue
        report = slice_smoke_test(
            model_path,
            profile_path,
            allowed_warnings=allowed_warnings,
        )
        reports.append(report)
        if not report["valid"]:
            failures.extend(
                f"slice_job_failed:{index}:{failure}"
                for failure in report["failures"]
            )
    return reports, failures


def release_product(
    delivery_directory: str | Path,
    project_spec: str | Path,
    archive_path: str | Path,
    consecutive_passes: int = 2,
    signing_private_key: str | Path | None = None,
    trusted_public_key: str | Path | None = None,
    trusted_physical_public_key: str | Path | None = None,
) -> dict:
    delivery = Path(delivery_directory).resolve()
    spec_path = Path(project_spec).resolve()
    requested_archive = Path(archive_path).expanduser()
    if requested_archive.is_symlink():
        return {
            "valid": False,
            "status": "BLOCKED",
            "failures": ["archive_symlink_forbidden"],
        }
    archive = requested_archive.resolve()
    archive.unlink(missing_ok=True)
    stale_report = delivery / "validation" / "product-release-report.json"
    if stale_report.parent.is_symlink():
        return {
            "valid": False,
            "status": "BLOCKED",
            "failures": ["validation_directory_symlink_forbidden"],
        }
    if stale_report.is_file() and not stale_report.is_symlink():
        stale_report.unlink()
    failures: list[str] = []
    pass_reports: list[dict] = []
    if delivery == archive or delivery in archive.parents:
        return {
            "valid": False,
            "status": "BLOCKED",
            "failures": ["archive_inside_delivery_tree_forbidden"],
        }
    if signing_private_key is None:
        failures.append("release_signing_key_required")
    if trusted_public_key is None:
        failures.append("trusted_public_key_required")
    if (
        trusted_public_key is not None
        and trusted_physical_public_key is not None
        and public_key_fingerprint(trusted_public_key)
        == public_key_fingerprint(trusted_physical_public_key)
    ):
        failures.append("physical_inspector_key_must_be_separate")

    if consecutive_passes < 2:
        failures.append("consecutive_passes_must_be_at_least_two")
    try:
        specification = json.loads(spec_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {
            "valid": False,
            "status": "BLOCKED",
            "failures": ["project_spec_invalid_json"],
        }
    if not isinstance(specification, dict):
        return {
            "valid": False,
            "status": "BLOCKED",
            "failures": ["project_spec_must_be_object"],
        }
    if delivery not in spec_path.parents:
        return {
            "valid": False,
            "status": "BLOCKED",
            "failures": ["project_spec_must_be_inside_delivery"],
        }
    required_sections = {"digital_validation": dict}
    for section, expected_type in required_sections.items():
        if not isinstance(specification.get(section), expected_type):
            failures.append(f"product_contract_section_missing:{section}")
    failures.extend(_product_contract_failures(specification))
    failures.extend(_release_geometry_contract_failures(delivery, specification))

    for _ in range(max(consecutive_passes, 0)):
        report = _run_complete_pass(
            delivery,
            spec_path,
            specification,
            trusted_physical_public_key=trusted_physical_public_key,
        )
        pass_reports.append(report)
        failures.extend(report["failures"])

    stable_views = [
        json.dumps(_stable_validation_view(report), sort_keys=True)
        for report in pass_reports
    ]
    if stable_views and len(set(stable_views)) != 1:
        failures.append("consecutive_complete_passes_differ")

    validation_directory = delivery / "validation"
    if validation_directory.is_symlink() or validation_directory.parent.is_symlink():
        return {
            "valid": False,
            "status": "BLOCKED",
            "failures": ["validation_directory_symlink_forbidden"],
        }
    try:
        resolved_validation = validation_directory.resolve()
    except OSError:
        return {
            "valid": False,
            "status": "BLOCKED",
            "failures": ["validation_directory_invalid"],
        }
    if delivery != resolved_validation and delivery not in resolved_validation.parents:
        return {
            "valid": False,
            "status": "BLOCKED",
            "failures": ["validation_directory_escape"],
        }
    validation_directory.mkdir(parents=True, exist_ok=True)
    intended_status = "DIGITAL_PASS"
    if (
        not failures
        and pass_reports
        and pass_reports[-1]["gate"].get("status") == "PHYSICAL_EVIDENCE_PASS"
    ):
        intended_status = "PHYSICAL_VALIDATED"
    prepackage_report = {
        "valid": not failures,
        "status": "PREPACKAGE_PASS" if not failures else "BLOCKED",
        "intended_release_status": intended_status,
        "consecutive_passes": consecutive_passes,
        "failures": sorted(set(failures)),
        "pass_reports": pass_reports,
    }
    report_path = validation_directory / "product-release-report.json"
    if report_path.is_symlink():
        return {
            **prepackage_report,
            "valid": False,
            "status": "BLOCKED",
            "failures": ["release_report_symlink_forbidden"],
        }
    _write_json_atomic(report_path, prepackage_report, delivery)

    if failures:
        return {
            **prepackage_report,
            "archive": str(archive),
            "report": str(report_path),
        }

    archive.parent.mkdir(parents=True, exist_ok=True)
    descriptor, candidate_name = tempfile.mkstemp(
        prefix=f".{archive.stem}-candidate-",
        suffix=archive.suffix or ".zip",
        dir=archive.parent,
    )
    os.close(descriptor)
    candidate = Path(candidate_name)
    candidate.unlink(missing_ok=True)

    def block_late(stage_report: dict, late_failures: list[str], **details) -> dict:
        archive.unlink(missing_ok=True)
        blocked = {
            **stage_report,
            "valid": False,
            "status": "BLOCKED",
            "failures": sorted(set(late_failures)),
            "archive": str(archive),
            "report": str(report_path),
            **details,
        }
        _write_json_atomic(report_path, blocked, delivery)
        return blocked

    def revalidate_extracted(package: Path, label: str) -> dict:
        with tempfile.TemporaryDirectory(prefix=f"{label}-extract-") as directory:
            extracted = Path(directory) / "release"
            extraction = extract_release(
                package,
                extracted,
                trusted_public_key=trusted_public_key,
            )
            if not extraction["valid"]:
                return {
                    "valid": False,
                    "failures": extraction["failures"],
                    "extraction": extraction,
                    "passes": [],
                }
            extracted = Path(extraction["destination"]).resolve()
            relative_spec = spec_path.relative_to(delivery)
            extracted_spec = extracted / relative_spec
            try:
                extracted_specification = json.loads(
                    extracted_spec.read_text(encoding="utf-8")
                )
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                return {
                    "valid": False,
                    "failures": ["extracted_project_spec_invalid"],
                    "extraction": extraction,
                    "passes": [],
                }
            extracted_passes = [
                _run_complete_pass(
                    extracted,
                    extracted_spec,
                    extracted_specification,
                    trusted_physical_public_key=trusted_physical_public_key,
                )
                for _ in range(consecutive_passes)
            ]
            extracted_failures = [
                failure
                for report in extracted_passes
                for failure in report["failures"]
            ]
            stable = [
                json.dumps(_stable_validation_view(report), sort_keys=True)
                for report in extracted_passes
            ]
            if stable and len(set(stable)) != 1:
                extracted_failures.append(
                    "post_extract_complete_passes_differ"
                )
            return {
                "valid": not extracted_failures,
                "failures": sorted(set(extracted_failures)),
                "extraction": extraction,
                "passes": extracted_passes,
            }

    try:
        candidate_build = build_release(
            delivery,
            candidate,
            specification["project_name"],
            release_status="PREPACKAGE_PASS",
            signing_private_key=signing_private_key,
            trusted_public_key=trusted_public_key,
        )
        if not candidate_build["valid"]:
            return block_late(
                prepackage_report,
                candidate_build["failures"],
                package_candidate=candidate_build,
            )
        candidate_validation = validate_release(
            candidate,
            trusted_public_key=trusted_public_key,
        )
        if not candidate_validation["valid"]:
            return block_late(
                prepackage_report,
                candidate_validation["failures"],
                package_candidate=candidate_build,
                package_candidate_reopen=candidate_validation,
            )
        candidate_complete = revalidate_extracted(candidate, "candidate")
        if not candidate_complete["valid"]:
            return block_late(
                prepackage_report,
                candidate_complete["failures"],
                package_candidate=candidate_build,
                package_candidate_reopen=candidate_validation,
                package_candidate_complete_revalidation=candidate_complete,
            )

        embedded_report = {
            **prepackage_report,
            "status": intended_status,
            "package_candidate_verified": True,
            "package_candidate_reopen": _stable_validation_view(
                candidate_validation
            ),
            "package_candidate_complete_revalidation": _stable_validation_view(
                candidate_complete
            ),
        }
        with tempfile.TemporaryDirectory(prefix="final-release-stage-") as stage_directory:
            staged_delivery = Path(stage_directory) / "delivery"
            shutil.copytree(delivery, staged_delivery)
            staged_report = staged_delivery / report_path.relative_to(delivery)
            _write_json_atomic(staged_report, embedded_report, staged_delivery)
            build = build_release(
                staged_delivery,
                archive,
                specification["project_name"],
                release_status=intended_status,
                signing_private_key=signing_private_key,
                trusted_public_key=trusted_public_key,
            )
            if not build["valid"]:
                return block_late(
                    embedded_report,
                    build["failures"],
                    package_build=build,
                )

            final_validation = validate_release(
                archive,
                trusted_public_key=trusted_public_key,
            )
            if not final_validation["valid"]:
                return block_late(
                    embedded_report,
                    final_validation["failures"],
                    package_build=build,
                    package_reopen=final_validation,
                )
            final_complete = revalidate_extracted(archive, "final")
            if not final_complete["valid"]:
                return block_late(
                    embedded_report,
                    final_complete["failures"],
                    package_build=build,
                    package_reopen=final_validation,
                    package_complete_revalidation=final_complete,
                )

        _write_json_atomic(report_path, embedded_report, delivery)
        return {
            **embedded_report,
            "archive": str(archive),
            "archive_sha256": final_validation["archive_sha256"],
            "report": str(report_path),
            "package_build": build,
            "package_reopen": final_validation,
            "package_complete_revalidation": final_complete,
        }
    finally:
        candidate.unlink(missing_ok=True)


def main() -> None:  # pragma: no cover - CLI wrapper
    parser = argparse.ArgumentParser(
        description="Run two-pass product validation and package the release."
    )
    parser.add_argument("delivery_directory", type=Path)
    parser.add_argument("project_spec", type=Path)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--passes", type=int, default=2)
    parser.add_argument("--signing-private-key", type=Path, required=True)
    parser.add_argument("--trusted-public-key", type=Path, required=True)
    parser.add_argument("--trusted-physical-public-key", type=Path)
    parser.add_argument("--output", type=Path)
    arguments = parser.parse_args()
    report = release_product(
        arguments.delivery_directory,
        arguments.project_spec,
        arguments.archive,
        consecutive_passes=arguments.passes,
        signing_private_key=arguments.signing_private_key,
        trusted_public_key=arguments.trusted_public_key,
        trusted_physical_public_key=arguments.trusted_physical_public_key,
    )
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if arguments.output:
        arguments.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    raise SystemExit(0 if report["valid"] else 1)


if __name__ == "__main__":  # pragma: no cover
    main()
