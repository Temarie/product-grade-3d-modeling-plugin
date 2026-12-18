#!/usr/bin/env python3
"""Build and validate a safe, self-auditing 3D model release archive."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import subprocess
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from artifact_validation import validate_artifact
from independent_open_check import independent_open_check
from mesh_audit import audit_stl
from validate_3mf import validate_3mf


DELIVERY_EXTENSIONS = {
    ".stl",
    ".3mf",
    ".step",
    ".stp",
    ".obj",
    ".mtl",
    ".scad",
    ".fcstd",
    ".blend",
    ".dxf",
    ".svg",
    ".pdf",
    ".png",
    ".jpg",
    ".jpeg",
    ".bmp",
    ".tga",
    ".webp",
    ".exr",
    ".bin",
    ".txt",
    ".md",
    ".csv",
    ".yaml",
    ".yml",
    ".json",
    ".sig",
    ".ini",
    ".gcode",
    ".gltf",
    ".glb",
    ".iges",
    ".igs",
    ".brep",
    ".brp",
    ".x_t",
    ".x_b",
    ".f3d",
    ".f3z",
    ".sldprt",
    ".sldasm",
    ".ipt",
    ".iam",
    ".3dm",
}

MAX_ARCHIVE_ENTRIES = 5000
MAX_ARCHIVE_ENTRY_BYTES = 512 * 1024 * 1024
MAX_ARCHIVE_TOTAL_BYTES = 2 * 1024 * 1024 * 1024
MAX_COMPRESSION_RATIO = 500
MAX_MANIFEST_BYTES = 8 * 1024 * 1024
MAX_INPUT_FILE_BYTES = 512 * 1024 * 1024
MAX_INPUT_TOTAL_BYTES = 2 * 1024 * 1024 * 1024
IGNORED_NAMES = {".DS_Store", ".coverage"}
IGNORED_PARTS = {"__pycache__"}
FORBIDDEN_TEMP_SUFFIXES = {".tmp", ".temp", ".bak", ".swp", ".swo", "~"}
PRIVATE_KEY_MARKERS = (
    b"-----BEGIN PRIVATE KEY-----",
    b"-----BEGIN ENCRYPTED PRIVATE KEY-----",
    b"-----BEGIN RSA PRIVATE KEY-----",
    b"-----BEGIN EC PRIVATE KEY-----",
    b"-----BEGIN OPENSSH PRIVATE KEY-----",
)
RELEASE_GEOMETRY_EXTENSIONS = {
    ".stl",
    ".3mf",
    ".step",
    ".stp",
    ".obj",
    ".gltf",
    ".glb",
    ".brep",
    ".brp",
}
STRUCTURED_ARTIFACT_EXTENSIONS = {
    ".pdf",
    ".png",
    ".jpg",
    ".jpeg",
    ".svg",
    ".dxf",
}
TRUSTED_OPENSSL_CANDIDATES = (Path("/usr/bin/openssl"),)
MINIMUM_RSA_BITS = 3072


def sha256_path(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _contains_private_key(path: Path) -> bool:
    overlap = max(len(marker) for marker in PRIVATE_KEY_MARKERS) - 1
    tail = b""
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            payload = tail + chunk
            if any(marker in payload for marker in PRIVATE_KEY_MARKERS):
                return True
            tail = payload[-overlap:]
    return False


def _safe_archive_name(name: str) -> bool:
    path = PurePosixPath(name)
    return (
        name != ""
        and not path.is_absolute()
        and ".." not in path.parts
        and "\\" not in name
        and "\x00" not in name
    )


def _public_audit(audit: dict) -> dict:
    return {
        key: value
        for key, value in audit.items()
        if key not in {"path"}
    }


def _trusted_openssl() -> Path | None:
    for candidate in TRUSTED_OPENSSL_CANDIDATES:
        try:
            if (
                candidate.is_file()
                and not candidate.is_symlink()
                and os.access(candidate, os.X_OK)
                and candidate.stat().st_uid == 0
                and not candidate.stat().st_mode & (stat.S_IWGRP | stat.S_IWOTH)
            ):
                return candidate
        except OSError:
            continue
    return None


def _run_openssl(arguments: list[str]) -> tuple[bool, str]:
    executable = _trusted_openssl()
    if executable is None:
        return False, "openssl_not_found"
    try:
        completed = subprocess.run(
            [str(executable), *arguments],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False, "openssl_launch_failed"
    if completed.returncode != 0:
        return False, "openssl_operation_failed"
    return True, ""


def _key_failure(key: Path, public: bool) -> str | None:
    if not key.is_file() or key.is_symlink() or key.parent.is_symlink():
        return "trusted_public_key_invalid" if public else "signing_private_key_invalid"
    arguments = ["pkey"]
    if public:
        arguments.append("-pubin")
    arguments.extend(["-in", str(key), "-text", "-noout"])
    valid, failure = _run_openssl(arguments)
    if not valid:
        return failure
    executable = _trusted_openssl()
    if executable is None:
        return "openssl_not_found"
    completed = subprocess.run(
        [str(executable), *arguments],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    output = f"{completed.stdout}\n{completed.stderr}"
    marker = "Public-Key:" if public else "Private-Key:"
    if marker not in output or "modulus:" not in output.lower():
        return "trusted_public_key_must_be_rsa" if public else "signing_private_key_must_be_rsa"
    import re

    match = re.search(rf"{re.escape(marker)}\s*\((\d+)\s+bit", output)
    if match is None or int(match.group(1)) < MINIMUM_RSA_BITS:
        return (
            "trusted_public_key_rsa_too_small"
            if public
            else "signing_private_key_rsa_too_small"
        )
    return None


def _sign_manifest(manifest_path: Path, private_key: Path, signature: Path) -> str | None:
    key_failure = _key_failure(private_key, public=False)
    if key_failure:
        return key_failure
    valid, failure = _run_openssl(
        [
            "dgst",
            "-sha256",
            "-sign",
            str(private_key),
            "-out",
            str(signature),
            str(manifest_path),
        ]
    )
    if not valid:
        return failure
    if not signature.is_file() or signature.stat().st_size <= 0:
        return "manifest_signature_missing"
    return None


def _verify_manifest_signature(
    manifest_path: Path,
    signature: Path,
    trusted_public_key: Path,
) -> str | None:
    key_failure = _key_failure(trusted_public_key, public=True)
    if key_failure:
        return key_failure
    if not signature.is_file() or signature.is_symlink():
        return "manifest_signature_missing"
    valid, failure = _run_openssl(
        [
            "dgst",
            "-sha256",
            "-verify",
            str(trusted_public_key),
            "-signature",
            str(signature),
            str(manifest_path),
        ]
    )
    return None if valid else failure


def verify_detached_signature(
    payload_path: str | Path,
    signature_path: str | Path,
    trusted_public_key: str | Path,
) -> str | None:
    return _verify_manifest_signature(
        Path(payload_path),
        Path(signature_path),
        Path(trusted_public_key),
    )


def public_key_fingerprint(trusted_public_key: str | Path) -> str | None:
    key = Path(trusted_public_key)
    if _key_failure(key, public=True):
        return None
    executable = _trusted_openssl()
    if executable is None:
        return None
    try:
        completed = subprocess.run(
            [
                str(executable),
                "pkey",
                "-pubin",
                "-in",
                str(key),
                "-outform",
                "DER",
            ],
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    return hashlib.sha256(completed.stdout).hexdigest()


def _scan_input_directory(input_directory: Path) -> tuple[list[dict], list[str]]:
    files: list[dict] = []
    failures: list[str] = []
    total_bytes = 0

    for path in sorted(input_directory.rglob("*")):
        relative_path = path.relative_to(input_directory)
        if path.name in IGNORED_NAMES or any(
            part in IGNORED_PARTS for part in relative_path.parts
        ) or path.suffix.lower() == ".pyc":
            continue
        if path.is_symlink():
            failures.append(f"symlink_not_allowed:{path.relative_to(input_directory)}")
            continue
        if not path.is_file():
            continue

        relative = path.relative_to(input_directory).as_posix()
        lower_name = path.name.lower()
        if (
            any(part.startswith(".") for part in relative_path.parts)
            or any(lower_name.endswith(suffix) for suffix in FORBIDDEN_TEMP_SUFFIXES)
            or ".tmp." in lower_name
            or ".temp." in lower_name
        ):
            failures.append(f"temporary_or_hidden_file_forbidden:{relative}")
            continue
        if not _safe_archive_name(relative):
            failures.append(f"unsafe_path:{relative}")
            continue
        if not relative.isascii():
            failures.append(f"non_ascii_delivery_name:{relative}")
        if path.suffix.lower() not in DELIVERY_EXTENSIONS:
            failures.append(f"unsupported_delivery_extension:{relative}")
        size = path.stat().st_size
        total_bytes += size
        if size > MAX_INPUT_FILE_BYTES:
            failures.append(f"input_file_too_large:{relative}")
            continue
        if total_bytes > MAX_INPUT_TOTAL_BYTES:
            failures.append("input_total_size_limit_exceeded")
            break
        try:
            contains_private_key = _contains_private_key(path)
        except OSError:
            failures.append(f"input_file_unreadable:{relative}")
            continue
        if contains_private_key:
            failures.append(f"private_key_material_forbidden:{relative}")
            continue

        entry = {
            "path": relative,
            "bytes": size,
            "sha256": sha256_path(path),
        }
        if path.suffix.lower() == ".stl":
            audit = audit_stl(path)
            entry["mesh_audit"] = _public_audit(audit)
            if not audit["valid"]:
                failures.extend(
                    f"invalid_stl:{relative}:{failure}"
                    for failure in audit["failures"]
                )
        elif path.suffix.lower() == ".3mf":
            audit = validate_3mf(path)
            entry["model_audit"] = _public_audit(audit)
            if not audit["valid"]:
                failures.extend(
                    f"invalid_3mf:{relative}:{failure}"
                    for failure in audit["failures"]
                )
        elif path.suffix.lower() in {
            ".step",
            ".stp",
            ".brep",
            ".brp",
            ".obj",
            ".gltf",
            ".glb",
        }:
            audit = independent_open_check(path, require_two_readers=False)
            entry["independent_open"] = _public_audit(audit)
            if not audit["valid"]:
                failures.extend(
                    f"invalid_interchange:{relative}:{failure}"
                    for failure in audit["failures"]
                )
        elif path.suffix.lower() in STRUCTURED_ARTIFACT_EXTENSIONS:
            audit = validate_artifact(path)
            entry["artifact_audit"] = _public_audit(audit)
            if not audit["valid"]:
                failures.extend(
                    f"invalid_artifact:{relative}:{failure}"
                    for failure in audit["failures"]
                )
        files.append(entry)
    if not files:
        failures.append("empty_release")
    if not any(
        Path(entry["path"]).suffix.lower() in RELEASE_GEOMETRY_EXTENSIONS
        for entry in files
    ):
        failures.append("release_geometry_missing")
    return files, failures


def build_release(
    input_directory: str | Path,
    archive_path: str | Path,
    project_name: str,
    release_status: str = "UNVERIFIED_PACKAGE",
    signing_private_key: str | Path | None = None,
    trusted_public_key: str | Path | None = None,
) -> dict:
    source = Path(input_directory).resolve()
    requested_archive = Path(archive_path).expanduser()
    if requested_archive.is_symlink() or requested_archive.parent.is_symlink():
        return {
            "valid": False,
            "archive": str(requested_archive),
            "failures": ["archive_symlink_forbidden"],
        }
    archive = requested_archive.resolve()
    if source == archive or source in archive.parents:
        return {
            "valid": False,
            "archive": str(archive),
            "failures": ["archive_inside_input_tree_forbidden"],
        }
    archive.unlink(missing_ok=True)
    if not source.is_dir():
        return {
            "valid": False,
            "archive": str(archive),
            "failures": ["input_directory_not_found"],
        }
    files, failures = _scan_input_directory(source)
    accepted_statuses = {
        "UNVERIFIED_PACKAGE",
        "PREPACKAGE_PASS",
        "DIGITAL_PASS",
        "PHYSICAL_VALIDATED",
    }
    if release_status not in accepted_statuses:
        failures.append("invalid_release_status")
    if release_status in {"DIGITAL_PASS", "PHYSICAL_VALIDATED"}:
        report_path = source / "validation" / "product-release-report.json"
        try:
            release_report = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            failures.append("product_release_report_required")
        else:
            if release_report.get("status") != release_status:
                failures.append("product_release_report_status_mismatch")
    private_key = (
        Path(signing_private_key).expanduser()
        if signing_private_key is not None
        else None
    )
    public_key = (
        Path(trusted_public_key).expanduser()
        if trusted_public_key is not None
        else None
    )
    if private_key is None:
        failures.append("release_signing_key_required")
    if public_key is None:
        failures.append("trusted_public_key_required")
    report = {
        "valid": not failures,
        "archive": str(archive),
        "failures": failures,
        "file_count": len(files),
    }
    if failures:
        return report

    manifest = {
        "schema_version": 2,
        "project_name": project_name,
        "release_status": release_status,
        "units": "millimeter",
        "signature_algorithm": "RSA-SHA256",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "files": files,
    }

    try:
        archive.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{archive.stem}-",
            suffix=archive.suffix or ".zip",
            dir=archive.parent,
        )
    except OSError as error:
        return {
            **report,
            "valid": False,
            "failures": [f"archive_temp_create_failed:{error}"],
        }
    os.close(descriptor)
    temporary_archive = Path(temporary_name)
    temporary_archive.unlink(missing_ok=True)

    try:
        with tempfile.TemporaryDirectory(prefix="release-sign-") as sign_directory:
            manifest_path = Path(sign_directory) / "manifest.json"
            signature_path = Path(sign_directory) / "manifest.sig"
            manifest_payload = (
                json.dumps(manifest, ensure_ascii=True, indent=2) + "\n"
            ).encode("ascii")
            manifest_path.write_bytes(manifest_payload)
            signature_failure = _sign_manifest(
                manifest_path,
                private_key,
                signature_path,
            )
            if signature_failure:
                temporary_archive.unlink(missing_ok=True)
                return {
                    **report,
                    "valid": False,
                    "failures": [signature_failure],
                }
            signature_payload = signature_path.read_bytes()
        with zipfile.ZipFile(
            temporary_archive,
            "w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=9,
        ) as package:
            for entry in files:
                package.write(source / entry["path"], entry["path"])
            package.writestr("manifest.json", manifest_payload)
            package.writestr("manifest.sig", signature_payload)
        validation = validate_release(
            temporary_archive,
            trusted_public_key=public_key,
        )
    except (OSError, RuntimeError, zipfile.BadZipFile) as error:
        temporary_archive.unlink(missing_ok=True)
        return {
            **report,
            "valid": False,
            "failures": [f"archive_build_failed:{error}"],
        }
    if not validation["valid"]:
        temporary_archive.unlink(missing_ok=True)
        return validation
    temporary_archive.replace(archive)
    return {
        **report,
        "valid": True,
        "archive_sha256": sha256_path(archive),
        "validation": validation,
    }


def validate_release(
    archive_path: str | Path,
    trusted_public_key: str | Path | None = None,
) -> dict:
    archive = Path(archive_path)
    failures: list[str] = []
    public_key = (
        Path(trusted_public_key).expanduser()
        if trusted_public_key is not None
        else None
    )
    if not archive.is_file():
        return {
            "valid": False,
            "archive": str(archive),
            "failures": ["archive_not_found"],
        }

    try:
        package = zipfile.ZipFile(archive)
    except (OSError, zipfile.BadZipFile):
        return {
            "valid": False,
            "archive": str(archive),
            "failures": ["invalid_zip"],
        }

    with package:
        names = package.namelist()
        if len(names) != len(set(names)):
            failures.append("duplicate_archive_entry")
        infos = package.infolist()
        if len(infos) > MAX_ARCHIVE_ENTRIES:
            failures.append("archive_entry_limit_exceeded")
        total_uncompressed = 0
        preflight_blocked = False
        for info in infos:
            if not _safe_archive_name(info.filename):
                failures.append(f"unsafe_archive_path:{info.filename}")
            unix_mode = info.external_attr >> 16
            if stat.S_ISLNK(unix_mode):
                failures.append(f"archive_symlink_not_allowed:{info.filename}")
            if info.flag_bits & 0x1:
                failures.append(f"encrypted_archive_entry:{info.filename}")
            if info.file_size > MAX_ARCHIVE_ENTRY_BYTES:
                failures.append(f"archive_entry_too_large:{info.filename}")
                preflight_blocked = True
            total_uncompressed += info.file_size
            if info.compress_size and info.file_size / info.compress_size > MAX_COMPRESSION_RATIO:
                failures.append(f"suspicious_compression_ratio:{info.filename}")
                preflight_blocked = True
        if total_uncompressed > MAX_ARCHIVE_TOTAL_BYTES:
            failures.append("archive_total_size_limit_exceeded")
            preflight_blocked = True
        if len(infos) > MAX_ARCHIVE_ENTRIES:
            preflight_blocked = True
        if preflight_blocked:
            return {
                "valid": False,
                "archive": str(archive),
                "archive_sha256": sha256_path(archive),
                "failures": failures,
            }

        if "manifest.json" not in names:
            failures.append("manifest_missing")
            return {
                "valid": False,
                "archive": str(archive),
                "failures": failures,
            }
        try:
            manifest_info = package.getinfo("manifest.json")
        except KeyError:
            manifest_info = None
        if manifest_info and manifest_info.file_size > MAX_MANIFEST_BYTES:
            failures.append("manifest_too_large")
            return {
                "valid": False,
                "archive": str(archive),
                "archive_sha256": sha256_path(archive),
                "failures": failures,
            }

        try:
            manifest = json.loads(package.read("manifest.json"))
        except (
            KeyError,
            OSError,
            RuntimeError,
            UnicodeDecodeError,
            json.JSONDecodeError,
            zipfile.BadZipFile,
        ):
            failures.append("manifest_invalid")
            return {
                "valid": False,
                "archive": str(archive),
                "failures": failures,
            }
        if not isinstance(manifest, dict):
            failures.append("manifest_invalid_schema")
            return {
                "valid": False,
                "archive": str(archive),
                "failures": failures,
            }
        if manifest.get("schema_version") != 2:
            failures.append("manifest_schema_version_invalid")
        if (
            not isinstance(manifest.get("project_name"), str)
            or not manifest["project_name"].strip()
        ):
            failures.append("manifest_project_name_invalid")
        if manifest.get("units") != "millimeter":
            failures.append("manifest_units_invalid")
        if manifest.get("release_status") not in {
            "UNVERIFIED_PACKAGE",
            "PREPACKAGE_PASS",
            "DIGITAL_PASS",
            "PHYSICAL_VALIDATED",
        }:
            failures.append("manifest_release_status_invalid")
        if manifest.get("signature_algorithm") != "RSA-SHA256":
            failures.append("manifest_signature_algorithm_invalid")
        raw_files = manifest.get("files")
        if not isinstance(raw_files, list):
            failures.append("manifest_files_invalid")
            raw_files = []
        declared_paths = [
            entry.get("path")
            for entry in raw_files
            if isinstance(entry, dict)
        ]
        if len(declared_paths) != len(set(declared_paths)):
            failures.append("manifest_duplicate_file_path")

        declared = {
            entry.get("path"): entry
            for entry in raw_files
            if isinstance(entry, dict) and isinstance(entry.get("path"), str)
        }
        for relative, entry in declared.items():
            if not _safe_archive_name(relative):
                failures.append(f"unsafe_manifest_path:{relative}")
            if Path(relative).suffix.lower() not in DELIVERY_EXTENSIONS:
                failures.append(f"unsupported_manifest_extension:{relative}")
            if not isinstance(entry.get("bytes"), int) or entry["bytes"] < 0:
                failures.append(f"manifest_size_invalid:{relative}")
            digest = entry.get("sha256")
            if (
                not isinstance(digest, str)
                or len(digest) != 64
                or any(character not in "0123456789abcdef" for character in digest)
            ):
                failures.append(f"manifest_hash_invalid:{relative}")
        actual = {
            name
            for name in names
            if name not in {"manifest.json", "manifest.sig"} and not name.endswith("/")
        }
        if set(declared) != actual:
            failures.append("manifest_file_set_mismatch")

        if public_key is None:
            failures.append("trusted_public_key_required")
        elif "manifest.sig" not in names:
            failures.append("manifest_signature_missing")
        else:
            try:
                manifest_payload = package.read("manifest.json")
                signature_payload = package.read("manifest.sig")
            except (KeyError, OSError, RuntimeError, zipfile.BadZipFile):
                failures.append("manifest_signature_missing")
            else:
                with tempfile.TemporaryDirectory(prefix="manifest-auth-") as auth_directory:
                    auth_root = Path(auth_directory)
                    auth_manifest = auth_root / "manifest.json"
                    auth_signature = auth_root / "manifest.sig"
                    auth_manifest.write_bytes(manifest_payload)
                    auth_signature.write_bytes(signature_payload)
                    signature_failure = _verify_manifest_signature(
                        auth_manifest,
                        auth_signature,
                        public_key,
                    )
                if signature_failure:
                    failures.append(signature_failure)
        if failures:
            return {
                "valid": False,
                "archive": str(archive),
                "archive_sha256": sha256_path(archive),
                "failures": failures,
            }

        with tempfile.TemporaryDirectory(prefix="model-release-verify-") as directory:
            extraction_root = Path(directory)
            for info in package.infolist():
                if not _safe_archive_name(info.filename):
                    continue
                destination = (extraction_root / info.filename).resolve()
                if extraction_root.resolve() not in destination.parents and destination != extraction_root.resolve():
                    failures.append(f"unsafe_extraction_target:{info.filename}")
                    continue
                if info.is_dir():
                    destination.mkdir(parents=True, exist_ok=True)
                    continue
                destination.parent.mkdir(parents=True, exist_ok=True)
                try:
                    with package.open(info) as source, destination.open("wb") as target:
                        shutil.copyfileobj(source, target)
                except (
                    OSError,
                    RuntimeError,
                    EOFError,
                    zipfile.BadZipFile,
                ):
                    failures.append(f"archive_entry_extract_failed:{info.filename}")

            for relative, entry in declared.items():
                extracted = extraction_root / relative
                if not extracted.is_file():
                    failures.append(f"missing_after_extract:{relative}")
                    continue
                if sha256_path(extracted) != entry.get("sha256"):
                    failures.append(f"hash_mismatch:{relative}")
                if extracted.stat().st_size != entry.get("bytes"):
                    failures.append(f"size_mismatch:{relative}")
                if extracted.suffix.lower() == ".stl":
                    audit = audit_stl(extracted)
                    if not audit["valid"]:
                        failures.extend(
                            f"reopen_invalid_stl:{relative}:{failure}"
                            for failure in audit["failures"]
                        )
                elif extracted.suffix.lower() == ".3mf":
                    audit = validate_3mf(extracted)
                    if not audit["valid"]:
                        failures.extend(
                            f"reopen_invalid_3mf:{relative}:{failure}"
                            for failure in audit["failures"]
                        )
                elif extracted.suffix.lower() in {
                    ".step",
                    ".stp",
                    ".brep",
                    ".brp",
                    ".obj",
                    ".gltf",
                    ".glb",
                }:
                    audit = independent_open_check(
                        extracted,
                        require_two_readers=False,
                    )
                    if not audit["valid"]:
                        failures.extend(
                            f"reopen_invalid_interchange:{relative}:{failure}"
                            for failure in audit["failures"]
                        )
                elif extracted.suffix.lower() in STRUCTURED_ARTIFACT_EXTENSIONS:
                    audit = validate_artifact(extracted)
                    if not audit["valid"]:
                        failures.extend(
                            f"reopen_invalid_artifact:{relative}:{failure}"
                            for failure in audit["failures"]
                        )

    return {
        "valid": not failures,
        "archive": str(archive),
        "archive_sha256": sha256_path(archive),
        "failures": failures,
    }


def extract_release(
    archive_path: str | Path,
    destination: str | Path,
    trusted_public_key: str | Path,
) -> dict:
    archive = Path(archive_path).resolve()
    requested_destination = Path(destination).expanduser()
    if requested_destination.is_symlink() or requested_destination.parent.is_symlink():
        return {
            "valid": False,
            "destination": str(requested_destination),
            "failures": ["destination_symlink_forbidden"],
        }
    target = requested_destination.resolve()
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        return {
            "valid": False,
            "destination": str(target),
            "failures": ["destination_must_be_empty"],
        }
    validation = validate_release(
        archive,
        trusted_public_key=trusted_public_key,
    )
    if not validation["valid"]:
        return {
            "valid": False,
            "destination": str(target),
            "failures": validation["failures"],
            "validation": validation,
        }
    target.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(archive) as package:
            for info in package.infolist():
                if not _safe_archive_name(info.filename):
                    continue
                output = (target / info.filename).resolve()
                if target != output and target not in output.parents:
                    return {
                        "valid": False,
                        "destination": str(target),
                        "failures": [f"unsafe_extraction_target:{info.filename}"],
                    }
                if info.is_dir():
                    output.mkdir(parents=True, exist_ok=True)
                    continue
                output.parent.mkdir(parents=True, exist_ok=True)
                with package.open(info) as source, output.open("wb") as sink:
                    shutil.copyfileobj(source, sink)
    except (OSError, RuntimeError, zipfile.BadZipFile) as error:
        return {
            "valid": False,
            "destination": str(target),
            "failures": [f"archive_extract_failed:{error}"],
        }
    return {
        "valid": True,
        "destination": str(target),
        "failures": [],
        "validation": validation,
    }


def main() -> None:  # pragma: no cover - CLI wrapper
    parser = argparse.ArgumentParser(
        description="Build or validate a safe 3D model release ZIP."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    build_parser = subparsers.add_parser("build")
    build_parser.add_argument("input_directory", type=Path)
    build_parser.add_argument("archive", type=Path)
    build_parser.add_argument("--project-name", required=True)
    build_parser.add_argument("--signing-private-key", type=Path, required=True)
    build_parser.add_argument("--trusted-public-key", type=Path, required=True)

    validate_parser = subparsers.add_parser("validate")
    validate_parser.add_argument("archive", type=Path)
    validate_parser.add_argument("--trusted-public-key", type=Path, required=True)

    arguments = parser.parse_args()
    if arguments.command == "build":
        report = build_release(
            arguments.input_directory,
            arguments.archive,
            arguments.project_name,
            signing_private_key=arguments.signing_private_key,
            trusted_public_key=arguments.trusted_public_key,
        )
    else:
        report = validate_release(
            arguments.archive,
            trusted_public_key=arguments.trusted_public_key,
        )

    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(0 if report["valid"] else 1)


if __name__ == "__main__":  # pragma: no cover
    main()
