from __future__ import annotations

import subprocess
import struct
import zlib
from pathlib import Path

from package_release import _trusted_openssl


def write_valid_png(path: Path) -> None:
    width = height = 128
    raw = b"".join(b"\x00" + b"\xff\x80\x20" * width for _ in range(height))

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + kind
            + payload
            + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
        )

    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def write_valid_pdf(path: Path) -> None:
    path.write_bytes(
        b"%PDF-1.4\n"
        b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
        b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
        b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 100 100]/Contents 4 0 R>>endobj\n"
        b"4 0 obj<</Length 45>>stream\n"
        b"BT /F1 12 Tf 10 50 Td (Inspection drawing) Tj ET\n"
        b"endstream endobj\n"
        + b"% documented inspection content\n" * 20
        +
        b"trailer<</Root 1 0 R>>\n%%EOF\n"
    )


def generate_test_keys(root: Path) -> tuple[Path, Path]:
    private_key = root / "release-private.pem"
    public_key = root / "release-public.pem"
    openssl = _trusted_openssl()
    if openssl is None:
        raise RuntimeError("trusted OpenSSL unavailable")
    subprocess.run(
        [
            str(openssl),
            "genpkey",
            "-algorithm",
            "RSA",
            "-pkeyopt",
            "rsa_keygen_bits:3072",
            "-out",
            str(private_key),
        ],
        capture_output=True,
        check=True,
    )
    subprocess.run(
        [
            str(openssl),
            "pkey",
            "-in",
            str(private_key),
            "-pubout",
            "-out",
            str(public_key),
        ],
        capture_output=True,
        check=True,
    )
    return private_key, public_key


def sign_payload(payload: Path, private_key: Path, signature: Path) -> None:
    openssl = _trusted_openssl()
    if openssl is None:
        raise RuntimeError("trusted OpenSSL unavailable")
    subprocess.run(
        [
            str(openssl),
            "dgst",
            "-sha256",
            "-sign",
            str(private_key),
            "-out",
            str(signature),
            str(payload),
        ],
        capture_output=True,
        check=True,
    )
