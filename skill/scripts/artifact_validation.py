#!/usr/bin/env python3
"""Validate common drawing, image, text, and structured review artifacts."""

from __future__ import annotations

import json
import struct
from pathlib import Path
from xml.etree import ElementTree


MAX_ARTIFACT_BYTES = 128 * 1024 * 1024


def _validate_png(payload: bytes) -> list[str]:
    failures: list[str] = []
    if len(payload) < 33 or not payload.startswith(b"\x89PNG\r\n\x1a\n"):
        return ["png_signature_invalid"]
    if payload[12:16] != b"IHDR":
        failures.append("png_ihdr_missing")
    else:
        width, height = struct.unpack(">II", payload[16:24])
        if width <= 0 or height <= 0:
            failures.append("png_dimensions_invalid")
        elif width < 64 or height < 64:
            failures.append("image_dimensions_too_small")
    if b"IEND" not in payload[-32:]:
        failures.append("png_iend_missing")
    return failures


def _validate_jpeg(payload: bytes) -> list[str]:
    if len(payload) < 4 or not payload.startswith(b"\xff\xd8") or not payload.endswith(
        b"\xff\xd9"
    ):
        return ["jpeg_structure_invalid"]
    offset = 2
    dimensions_found = False
    while offset + 4 <= len(payload):
        if payload[offset] != 0xFF:
            offset += 1
            continue
        marker = payload[offset + 1]
        offset += 2
        if marker in {0xD8, 0xD9} or 0xD0 <= marker <= 0xD7:
            continue
        if offset + 2 > len(payload):
            break
        length = struct.unpack(">H", payload[offset : offset + 2])[0]
        if length < 2 or offset + length > len(payload):
            break
        if marker in {
            0xC0,
            0xC1,
            0xC2,
            0xC3,
            0xC5,
            0xC6,
            0xC7,
            0xC9,
            0xCA,
            0xCB,
            0xCD,
            0xCE,
            0xCF,
        } and length >= 7:
            height, width = struct.unpack(">HH", payload[offset + 3 : offset + 7])
            dimensions_found = width > 0 and height > 0
            if dimensions_found and (width < 64 or height < 64):
                return ["image_dimensions_too_small"]
            break
        offset += length
    return [] if dimensions_found else ["jpeg_dimensions_missing"]


def _validate_svg(payload: bytes) -> list[str]:
    if b"<!DOCTYPE" in payload.replace(b"\x00", b"").upper():
        return ["svg_dtd_forbidden"]
    try:
        root = ElementTree.fromstring(payload)
    except ElementTree.ParseError:
        return ["svg_xml_invalid"]
    if root.tag.rsplit("}", 1)[-1].lower() != "svg":
        return ["svg_root_invalid"]
    if not (
        root.attrib.get("viewBox")
        or (root.attrib.get("width") and root.attrib.get("height"))
    ):
        return ["svg_dimensions_missing"]
    return []


def validate_artifact(path: str | Path) -> dict:
    artifact = Path(path)
    if not artifact.is_file():
        return {"valid": False, "failures": ["artifact_missing"]}
    size = artifact.stat().st_size
    if size <= 0:
        return {"valid": False, "failures": ["artifact_empty"]}
    if size > MAX_ARTIFACT_BYTES:
        return {"valid": False, "failures": ["artifact_too_large"]}
    payload = artifact.read_bytes()
    suffix = artifact.suffix.lower()
    failures: list[str] = []
    if suffix == ".pdf":
        if not payload.startswith(b"%PDF-"):
            failures.append("pdf_header_invalid")
        if b"%%EOF" not in payload[-2048:]:
            failures.append("pdf_eof_missing")
        if b"/Type /Page" not in payload and b"/Type/Page" not in payload:
            failures.append("pdf_page_missing")
        if len(payload) < 512:
            failures.append("pdf_content_insufficient")
    elif suffix == ".png":
        failures.extend(_validate_png(payload))
    elif suffix in {".jpg", ".jpeg"}:
        failures.extend(_validate_jpeg(payload))
    elif suffix == ".svg":
        failures.extend(_validate_svg(payload))
    elif suffix == ".dxf":
        text = payload.decode("ascii", errors="ignore").upper()
        if "SECTION" not in text or "EOF" not in text:
            failures.append("dxf_structure_invalid")
    elif suffix == ".json":
        try:
            value = json.loads(payload)
        except (UnicodeDecodeError, json.JSONDecodeError):
            failures.append("json_invalid")
        else:
            if value in ({}, [], "", None):
                failures.append("json_content_empty")
    elif suffix in {".md", ".txt", ".csv", ".ini", ".yaml", ".yml"}:
        try:
            text = payload.decode("utf-8")
        except UnicodeDecodeError:
            failures.append("text_encoding_invalid")
        else:
            if len(text.strip()) < 12:
                failures.append("text_content_insufficient")
    return {
        "valid": not failures,
        "path": str(artifact),
        "bytes": size,
        "failures": failures,
    }
