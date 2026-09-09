import base64
import struct
import zlib

import pytest

from overlai.shot import MAX_PNG_BYTES, Shot


def png_bytes(width: int, height: int, *, padding: int = 0) -> bytes:
    """A minimal but valid PNG, built without a graphics library."""

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + kind
            + payload
            + struct.pack(">I", zlib.crc32(kind + payload))
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + b"\x00\x00\x00" * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"tEXt", b"pad\x00" + b"x" * padding)
        + chunk(b"IEND", b"")
    )


def test_dimensions_come_from_the_png_header():
    shot = Shot.from_png(png_bytes(1284, 612))
    assert (shot.width, shot.height) == (1284, 612)


def test_the_png_bytes_are_kept_verbatim():
    raw = png_bytes(8, 8)
    assert Shot.from_png(raw).png == raw


def test_the_data_uri_is_a_base64_png():
    raw = png_bytes(4, 4)
    uri = Shot.from_png(raw).data_uri
    assert uri.startswith("data:image/png;base64,")
    assert base64.b64decode(uri.split(",", 1)[1]) == raw


def test_anything_that_is_not_a_png_is_rejected():
    with pytest.raises(ValueError, match="not a PNG"):
        Shot.from_png(b"\xff\xd8\xff\xe0 jpeg for instance")


def test_a_truncated_png_is_rejected_rather_than_read_out_of_bounds():
    with pytest.raises(ValueError):
        Shot.from_png(b"\x89PNG\r\n\x1a\n" + b"\x00" * 4)


def test_the_label_reports_dimensions_and_size():
    label = Shot.from_png(png_bytes(320, 200)).label()
    assert "320" in label and "200" in label and "KiB" in label


def test_oversized_shots_are_flagged_for_downscaling():
    small = Shot.from_png(png_bytes(4, 4))
    assert not small.is_oversized
    assert Shot.from_png(png_bytes(4, 4, padding=MAX_PNG_BYTES)).is_oversized


def test_the_repr_summarises_rather_than_dumping_the_png():
    text = repr(Shot.from_png(png_bytes(64, 48)))
    assert "64x48" in text
    assert "PNG" not in text and "\\x89" not in text
    assert len(text) < 80
