#!/usr/bin/env python3
"""Apply project-spec contracts before a 3D model release is packaged."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from datetime import datetime
from pathlib import Path, PurePosixPath

from independent_open_check import independent_open_check
from artifact_validation import validate_artifact
from mesh_audit import audit_stl
from package_release import verify_detached_signature
from validate_3mf import validate_3mf


def _safe_relative_path(value: str) -> bool:
    path = PurePosixPath(value)
    return (
        bool(value)
        and not path.is_absolute()
        and ".." not in path.parts
        and "\\" not in value
        and "\x00" not in value
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _valid_timestamp(value: object) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return parsed.tzinfo is not None


def _validate_physical_evidence(
    root: Path,
    specification: dict,
    trusted_physical_public_key: str | Path | None,
) -> tuple[bool, list[str]]:
    physical = specification.get("physical_validation", {})
    if not isinstance(physical, dict):
        return False, ["physical_validation_contract_invalid"]
    status = str(physical.get("status", "not_run")).strip().lower()
    requested = status in {"passed", "validated", "complete"}
    if not requested:
        return False, []

    failures: list[str] = []
    required_text = (
        "test_coupon",
        "printer",
        "material",
        "manufacturing_process",
        "result_notes",
        "tested_at",
        "inspector",
        "evidence_path",
        "evidence_sha256",
        "attestation_path",
        "attestation_signature_path",
    )
    for field in required_text:
        if not isinstance(physical.get(field), str) or not physical[field].strip():
            failures.append(f"physical_validation_field_missing:{field}")
    if physical.get("revision") != specification.get("revision"):
        failures.append("physical_validation_revision_mismatch")
    if not _valid_timestamp(physical.get("tested_at")):
        failures.append("physical_validation_timestamp_invalid")

    evidence_value = physical.get("evidence_path")
    evidence_path = None
    if not isinstance(evidence_value, str) or not _safe_relative_path(evidence_value):
        failures.append("physical_validation_evidence_path_invalid")
    else:
        requested_evidence = root / evidence_value
        evidence_path = requested_evidence.resolve()
        if requested_evidence.is_symlink():
            failures.append("physical_validation_evidence_symlink_forbidden")
        elif root not in evidence_path.parents:
            failures.append("physical_validation_evidence_path_escape")
        elif not evidence_path.is_file():
            failures.append("physical_validation_evidence_missing")
        elif physical.get("evidence_sha256") != _sha256(evidence_path):
            failures.append("physical_validation_evidence_hash_mismatch")
        else:
            artifact_report = validate_artifact(evidence_path)
            if not artifact_report["valid"]:
                failures.extend(
                    f"physical_validation_evidence_invalid:{failure}"
                    for failure in artifact_report["failures"]
                )

    design = specification.get("design_intent", {})
    if physical.get("material") != design.get("material"):
        failures.append("physical_validation_material_mismatch")
    if (
        str(physical.get("manufacturing_process", "")).strip().lower()
        != str(design.get("manufacturing_process", "")).strip().lower()
    ):
        failures.append("physical_validation_process_mismatch")

    measurements = physical.get("measurements")
    dimension_contracts = {
        item.get("id"): item
        for item in specification.get("critical_dimensions", [])
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    measured_ids: set[str] = set()
    if not isinstance(measurements, list) or not measurements:
        failures.append("physical_validation_measurements_missing")
    else:
        for index, measurement in enumerate(measurements):
            if not isinstance(measurement, dict):
                failures.append(f"physical_measurement_invalid:{index}")
                continue
            if not isinstance(measurement.get("id"), str) or not measurement["id"].strip():
                failures.append(f"physical_measurement_id_missing:{index}")
                continue
            measurement_id = measurement["id"]
            if measurement_id in measured_ids:
                failures.append(f"physical_measurement_id_duplicate:{measurement_id}")
            measured_ids.add(measurement_id)
            dimension_contract = dimension_contracts.get(measurement_id)
            if dimension_contract is None:
                failures.append(f"physical_measurement_unknown_dimension:{measurement_id}")
                continue
            try:
                actual = float(measurement["actual_mm"])
                nominal = float(dimension_contract["nominal_mm"])
                minimum = nominal - float(dimension_contract["tolerance_minus_mm"])
                maximum = nominal + float(dimension_contract["tolerance_plus_mm"])
            except (KeyError, TypeError, ValueError):
                failures.append(f"physical_measurement_values_invalid:{index}")
                continue
            if not all(math.isfinite(value) for value in (actual, minimum, maximum)):
                failures.append(f"physical_measurement_values_non_finite:{index}")
            elif minimum > maximum:
                failures.append(f"physical_measurement_range_invalid:{index}")
            elif not minimum <= actual <= maximum:
                failures.append(f"physical_measurement_out_of_range:{index}")
    for dimension_id in dimension_contracts:
        if dimension_id not in measured_ids:
            failures.append(f"physical_measurement_missing:{dimension_id}")

    required_tests = design.get("physical_test_requirements", [])
    results = physical.get("functional_tests")
    if not isinstance(required_tests, list) or not required_tests:
        failures.append("physical_test_requirements_missing")
    elif not isinstance(results, list):
        failures.append("physical_functional_tests_missing")
    else:
        results_by_id = {
            result.get("id"): result
            for result in results
            if isinstance(result, dict) and isinstance(result.get("id"), str)
        }
        for requirement in required_tests:
            if not isinstance(requirement, dict) or not isinstance(
                requirement.get("id"),
                str,
            ):
                failures.append("physical_test_requirement_invalid")
                continue
            test_id = requirement["id"]
            result = results_by_id.get(test_id)
            if result is None:
                failures.append(f"physical_functional_test_missing:{test_id}")
                continue
            if result.get("unit") != requirement.get("unit"):
                failures.append(f"physical_functional_test_unit_mismatch:{test_id}")
                continue
            try:
                actual = float(result["actual"])
                minimum = float(requirement["minimum"])
                maximum = float(requirement["maximum"])
                cycles = int(result.get("cycles", 1))
                required_cycles = int(requirement.get("minimum_cycles", 1))
            except (KeyError, TypeError, ValueError):
                failures.append(f"physical_functional_test_values_invalid:{test_id}")
                continue
            if (
                not all(math.isfinite(value) for value in (actual, minimum, maximum))
                or minimum > maximum
                or not minimum <= actual <= maximum
                or cycles < required_cycles
            ):
                failures.append(f"physical_functional_test_failed:{test_id}")

    attestation_value = physical.get("attestation_path")
    signature_value = physical.get("attestation_signature_path")
    if trusted_physical_public_key is None:
        failures.append("physical_validation_trusted_key_required")
    elif not isinstance(attestation_value, str) or not _safe_relative_path(
        attestation_value
    ):
        failures.append("physical_attestation_path_invalid")
    elif not isinstance(signature_value, str) or not _safe_relative_path(
        signature_value
    ):
        failures.append("physical_attestation_signature_path_invalid")
    else:
        requested_attestation = root / attestation_value
        requested_signature = root / signature_value
        attestation = requested_attestation.resolve()
        signature = requested_signature.resolve()
        if (
            requested_attestation.is_symlink()
            or requested_signature.is_symlink()
            or root not in attestation.parents
            or root not in signature.parents
        ):
            failures.append("physical_attestation_path_escape")
        elif not attestation.is_file() or not signature.is_file():
            failures.append("physical_attestation_missing")
        else:
            try:
                attested = json.loads(attestation.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                failures.append("physical_attestation_invalid")
            else:
                expected = {
                    "schema_version": 1,
                    "project_name": specification.get("project_name"),
                    "revision": specification.get("revision"),
                    "inspector": physical.get("inspector"),
                    "material": physical.get("material"),
                    "manufacturing_process": physical.get("manufacturing_process"),
                    "evidence_sha256": physical.get("evidence_sha256"),
                    "measurements": physical.get("measurements"),
                    "functional_tests": physical.get("functional_tests"),
                    "tested_at": physical.get("tested_at"),
                }
                if attested != expected:
                    failures.append("physical_attestation_contract_mismatch")
                else:
                    signature_failure = verify_detached_signature(
                        attestation,
                        signature,
                        trusted_physical_public_key,
                    )
                    if signature_failure:
                        failures.append(
                            f"physical_attestation_signature:{signature_failure}"
                        )
    return not failures, failures


def _part_audit(path: Path, contract: dict) -> dict:
    suffix = path.suffix.lower()
    dimensions = contract.get("expected_dimensions_mm")
    try:
        tolerance = float(contract.get("dimension_tolerance_mm", 0.2))
    except (TypeError, ValueError):
        return {
            "valid": False,
            "path": str(path),
            "failures": ["invalid_dimension_tolerance"],
        }
    if not math.isfinite(tolerance) or tolerance < 0:
        return {
            "valid": False,
            "path": str(path),
            "failures": ["invalid_dimension_tolerance"],
        }
    try:
        if suffix == ".stl":
            return audit_stl(
                path,
                expected_components=contract.get("expected_components"),
                expected_dimensions_mm=dimensions,
                dimension_tolerance_mm=tolerance,
            )
        if suffix == ".3mf":
            return validate_3mf(
                path,
                expected_objects=contract.get("expected_objects"),
                expected_build_items=contract.get("expected_build_items"),
                minimum_resource_count=contract.get("minimum_resource_count"),
                expected_dimensions_mm=dimensions,
                dimension_tolerance_mm=tolerance,
            )
    except (TypeError, ValueError) as error:
        return {
            "valid": False,
            "path": str(path),
            "failures": [f"invalid_part_contract_value:{error}"],
        }
    if suffix in {".step", ".stp", ".brep", ".brp", ".obj", ".gltf", ".glb"}:
        return independent_open_check(
            path,
            require_two_readers=False,
            expected_dimensions_mm=dimensions,
            dimension_tolerance_mm=tolerance,
            expected_components=contract.get("expected_components"),
        )
    return {
        "valid": False,
        "path": str(path),
        "failures": [f"unsupported_contract_format:{suffix or 'none'}"],
    }


def run_release_gate(
    project_directory: str | Path,
    spec_path: str | Path,
    trusted_physical_public_key: str | Path | None = None,
) -> dict:
    root = Path(project_directory).resolve()
    specification_path = Path(spec_path).resolve()
    failures: list[str] = []
    audits: list[dict] = []

    if not root.is_dir():
        return {
            "valid": False,
            "status": "BLOCKED",
            "failures": ["project_directory_not_found"],
        }
    if not specification_path.is_file():
        return {
            "valid": False,
            "status": "BLOCKED",
            "failures": ["project_spec_not_found"],
        }

    try:
        specification = json.loads(specification_path.read_text(encoding="utf-8"))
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

    if specification.get("schema_version") != 1:
        failures.append("unsupported_spec_schema")
    if not isinstance(specification.get("project_name"), str) or not specification.get(
        "project_name", ""
    ).strip():
        failures.append("project_name_missing")
    if not isinstance(specification.get("revision"), str) or not specification.get(
        "revision", ""
    ).strip():
        failures.append("revision_missing")
    if specification.get("units") != "millimeter":
        failures.append("project_units_must_be_millimeter")
    design_intent = specification.get("design_intent")
    if not isinstance(design_intent, dict):
        failures.append("design_intent_missing")
    elif (
        not isinstance(design_intent.get("manufacturing_process"), str)
        or not design_intent["manufacturing_process"].strip()
    ):
        failures.append("manufacturing_process_missing")

    required_files = specification.get("required_files", [])
    if not isinstance(required_files, list):
        failures.append("required_files_must_be_list")
        required_files = []
    for required in required_files:
        if not isinstance(required, str) or not _safe_relative_path(required):
            failures.append(f"unsafe_project_path:{required}")
            continue
        required_path = root / required
        resolved_required = required_path.resolve()
        if (
            required_path.is_symlink()
            or root not in resolved_required.parents
            or not resolved_required.is_file()
        ):
            failures.append(f"required_file_missing:{required}")

    parts = specification.get("parts")
    if not isinstance(parts, list) or not parts:
        failures.append("parts_contract_missing")
        parts = []

    part_paths: set[str] = set()
    for contract in parts:
        if not isinstance(contract, dict) or not isinstance(contract.get("path"), str):
            failures.append("invalid_part_contract")
            continue
        relative = contract["path"]
        if relative in part_paths:
            failures.append(f"duplicate_part_contract:{relative}")
            continue
        part_paths.add(relative)
        quantity = contract.get("quantity", 1)
        if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity <= 0:
            failures.append(f"invalid_part_quantity:{relative}")
        if not _safe_relative_path(relative):
            failures.append(f"unsafe_project_path:{relative}")
            continue
        resolved = (root / relative).resolve()
        if (root / relative).is_symlink() or root not in resolved.parents:
            failures.append(f"unsafe_project_path:{relative}")
            continue
        if not resolved.is_file():
            failures.append(f"part_missing:{relative}")
            continue

        audit = _part_audit(resolved, contract)
        audits.append({"path": relative, "audit": audit})
        if not audit["valid"]:
            failures.extend(
                f"part_invalid:{relative}:{failure}"
                for failure in audit.get("failures", [])
            )

    physical_validated, physical_failures = _validate_physical_evidence(
        root,
        specification,
        trusted_physical_public_key,
    )
    failures.extend(physical_failures)

    if failures:
        status = "BLOCKED"
    elif physical_validated:
        status = "PHYSICAL_EVIDENCE_PASS"
    else:
        status = "AUTOMATED_CONTRACT_PASS"

    return {
        "valid": not failures,
        "status": status,
        "physical_validation": (
            "VALIDATED" if physical_validated else "NOT_VALIDATED"
        ),
        "project_name": specification.get("project_name"),
        "specification": str(specification_path),
        "failures": failures,
        "parts": audits,
    }


def main() -> None:  # pragma: no cover - CLI wrapper
    parser = argparse.ArgumentParser(
        description="Validate a 3D project against a machine-readable contract."
    )
    parser.add_argument("project_directory", type=Path)
    parser.add_argument("project_spec", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--trusted-physical-public-key", type=Path)
    arguments = parser.parse_args()

    report = run_release_gate(
        arguments.project_directory,
        arguments.project_spec,
        trusted_physical_public_key=arguments.trusted_physical_public_key,
    )
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if arguments.output:
        arguments.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    raise SystemExit(0 if report["valid"] else 1)


if __name__ == "__main__":  # pragma: no cover
    main()
