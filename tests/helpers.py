"""Small builders shared by tests."""

from __future__ import annotations

import struct
import zipfile
import zlib
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"


def png(width: int = 2, height: int = 2, rgb: tuple[int, int, int] = (255, 80, 0)) -> bytes:
    """A valid PNG of one flat colour."""

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    row = b"\x00" + bytes(rgb) * width
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(row * height))
        + chunk(b"IEND", b"")
    )


def sliced_3mf_with_preview(dest: Path, preview: bytes | None = None) -> Path:
    """The real OrcaSlicer fixture plus a plate preview, as a slicer's GUI would save it."""
    dest.write_bytes((FIXTURES / "p1s-two-colour.gcode.3mf").read_bytes())
    with zipfile.ZipFile(dest, "a") as z:
        z.writestr("Metadata/plate_1.png", preview if preview is not None else png(8, 8))
        z.writestr("Metadata/plate_1_small.png", png(1, 1))
    return dest
