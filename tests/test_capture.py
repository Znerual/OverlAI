"""Tests for the parts of Capture that don't need a user to draw a rectangle.

The portal round-trip itself is interactive and untested here; loading the file
it produces and shrinking an absurd one are not, and both have promises worth
holding to.
"""

import os

import gi

gi.require_version("GdkPixbuf", "2.0")
import pytest
from gi.repository import GdkPixbuf, GLib
from test_shot import png_bytes

from overlai.capture import _downscale, _load_and_delete
from overlai.shot import MAX_PNG_BYTES, Shot


def noisy_png(width: int, height: int) -> bytes:
    """A PNG of random pixels, so it cannot compress away to nothing."""
    pixels = os.urandom(width * height * 3)
    pixbuf = GdkPixbuf.Pixbuf.new_from_bytes(
        GLib.Bytes.new(pixels),
        GdkPixbuf.Colorspace.RGB,
        False,
        8,
        width,
        height,
        width * 3,
    )
    _ok, buffer = pixbuf.save_to_bufferv("png", [], [])
    return bytes(buffer)


def test_the_portal_file_is_read_and_then_deleted(tmp_path):
    # A screenshot of the user's screen must not outlive the window that
    # asked for it, and holding bytes means it cannot vanish before sending.
    path = tmp_path / "portal-shot.png"
    raw = png_bytes(120, 80)
    path.write_bytes(raw)

    shot = _load_and_delete(path.as_uri())

    assert shot.png == raw
    assert (shot.width, shot.height) == (120, 80)
    assert not path.exists()


def test_an_oversized_shot_is_capped_to_the_max_edge():
    raw = noisy_png(2600, 640)
    assert len(raw) > MAX_PNG_BYTES, "test fixture is not actually oversized"
    original = Shot.from_png(raw)

    shrunk = _downscale(original)

    assert max(shrunk.width, shrunk.height) <= 2560
    assert shrunk.size_bytes < original.size_bytes
    assert shrunk.width / shrunk.height == pytest.approx(
        original.width / original.height, abs=0.01
    ), "aspect ratio should be preserved"


def test_a_shot_within_the_cap_is_returned_untouched():
    shot = Shot.from_png(png_bytes(100, 100))
    assert _downscale(shot) is shot
