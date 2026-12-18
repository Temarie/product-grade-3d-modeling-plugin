from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import artifact_validation as artifact_module


class ArtifactValidationCoverageTests(unittest.TestCase):
    def test_file_preconditions_and_size_limit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            missing = artifact_module.validate_artifact(root / "missing.txt")
            empty_path = root / "empty.txt"
            empty_path.touch()
            empty = artifact_module.validate_artifact(empty_path)
            large_path = root / "large.txt"
            large_path.write_text("large enough content", encoding="utf-8")
            with patch.object(artifact_module, "MAX_ARTIFACT_BYTES", 4):
                large = artifact_module.validate_artifact(large_path)

        self.assertEqual(missing["failures"], ["artifact_missing"])
        self.assertEqual(empty["failures"], ["artifact_empty"])
        self.assertEqual(large["failures"], ["artifact_too_large"])

    def test_pdf_dxf_json_text_and_unknown_formats(self) -> None:
        cases = (
            (
                "bad.pdf",
                b"not a pdf",
                {
                    "pdf_header_invalid",
                    "pdf_eof_missing",
                    "pdf_page_missing",
                    "pdf_content_insufficient",
                },
            ),
            (
                "good.pdf",
                b"%PDF-1.7\n/Type /Page\n" + b"% drawing content\n" * 40 + b"%%EOF",
                set(),
            ),
            ("bad.dxf", b"HEADER", {"dxf_structure_invalid"}),
            ("good.dxf", b"0\nSECTION\n2\nENTITIES\n0\nEOF\n", set()),
            ("bad.json", b"{", {"json_invalid"}),
            ("empty.json", b"[]", {"json_content_empty"}),
            ("good.json", b'{"part": "housing"}', set()),
            ("bad.txt", b"\xff\xfe", {"text_encoding_invalid"}),
            ("short.yaml", b"tiny", {"text_content_insufficient"}),
            ("good.csv", b"name,value\npart,1\n", set()),
            ("opaque.bin", b"unrecognized but non-empty", set()),
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, payload, expected in cases:
                with self.subTest(name=name):
                    path = root / name
                    path.write_bytes(payload)
                    report = artifact_module.validate_artifact(path)
                    self.assertEqual(set(report["failures"]), expected)
                    self.assertEqual(report["valid"], not expected)
                    self.assertEqual(report["bytes"], len(payload))

    def test_png_structure_variants(self) -> None:
        signature = b"\x89PNG\r\n\x1a\n"
        base = signature + b"\x00\x00\x00\rIHDR" + struct.pack(">II", 128, 128)
        valid = base + b"\x08\x02\x00\x00\x00payloadIEND"
        cases = (
            (b"not png", {"png_signature_invalid"}),
            (
                signature
                + b"\x00\x00\x00\rNOPE"
                + struct.pack(">II", 128, 128)
                + b"padding-padding-IEND",
                {"png_ihdr_missing"},
            ),
            (
                signature
                + b"\x00\x00\x00\rIHDR"
                + struct.pack(">II", 0, 128)
                + b"padding-padding-IEND",
                {"png_dimensions_invalid"},
            ),
            (base + b"padding-without-end-marker", {"png_iend_missing"}),
            (valid, set()),
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "image.png"
            for payload, expected in cases:
                with self.subTest(expected=expected):
                    path.write_bytes(payload)
                    report = artifact_module.validate_artifact(path)
                    self.assertEqual(set(report["failures"]), expected)

    def test_jpeg_and_svg_structure_variants(self) -> None:
        valid_jpeg = (
            b"\xff\xd8"
            b"\x00"
            b"\xff\xc0\x00\x07\x08\x00\x80\x00\x80"
            b"\xff\xd9"
        )
        jpeg_cases = (
            (b"\xff\xd8bad", {"jpeg_structure_invalid"}),
            (b"\xff\xd8payload\xff\xd9", {"jpeg_dimensions_missing"}),
            (valid_jpeg, set()),
        )
        svg_cases = (
            (b"<!DOCTYPE svg><svg viewBox='0 0 1 1'/>", {"svg_dtd_forbidden"}),
            (b"<svg", {"svg_xml_invalid"}),
            (b"<html/>", {"svg_root_invalid"}),
            (b"<svg xmlns='http://www.w3.org/2000/svg'/>", {"svg_dimensions_missing"}),
            (b"<svg width='10' height='20'/>", set()),
            (b"<svg viewBox='0 0 10 20'/>", set()),
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            jpeg = root / "image.jpg"
            for payload, expected in jpeg_cases:
                with self.subTest(kind="jpeg", expected=expected):
                    jpeg.write_bytes(payload)
                    self.assertEqual(
                        set(artifact_module.validate_artifact(jpeg)["failures"]),
                        expected,
                    )
            svg = root / "drawing.svg"
            for payload, expected in svg_cases:
                with self.subTest(kind="svg", expected=expected):
                    svg.write_bytes(payload)
                    self.assertEqual(
                        set(artifact_module.validate_artifact(svg)["failures"]),
                        expected,
                    )


if __name__ == "__main__":
    unittest.main()
