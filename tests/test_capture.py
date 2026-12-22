"""Tests for the parts of Capture that don't need a user to draw a rectangle.

The portal round-trip itself is interactive and untested here; loading the file
it produces and shrinking an absurd one are not, and both have promises worth
holding to.
"""

import os

import gi

gi.require_version("GdkPixbuf", "2.0")
import pytest
from gi.repository import GdkPixbuf, Gio, GLib
from test_shot import png_bytes

from overlai import capture
from overlai.capture import _downscale, _load_and_delete, take_shot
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


# ---------- GNOME Shell reports a failure, then saves the file anyway ----------


class FailingPortal:
    """Answers like the portal does when GNOME's picker closes too early."""

    def __init__(self, code=Gio.IOErrorEnum.FAILED):
        self.code = code

    def take_screenshot(self, _parent, _flags, _cancellable, finished, _data):
        finished(self, None)

    def take_screenshot_finish(self, _result):
        raise GLib.Error.new_literal(
            Gio.io_error_quark(), "Screenshot failed", self.code
        )


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(capture, "_screenshots_folder", lambda: tmp_path)
    monkeypatch.setattr(capture, "_get_portal", FailingPortal)
    monkeypatch.setattr(capture, "_LATE_SECONDS", 0.5)
    monkeypatch.setattr(capture, "_LATE_POLL_MS", 5)
    return tmp_path


@pytest.fixture
def trash(tmp_path_factory, monkeypatch):
    """Stands in for the user's trash, which a test must not fill."""
    bin_ = tmp_path_factory.mktemp("trash")

    def move(gfile):
        path = gfile.get_path()
        os.rename(path, bin_ / os.path.basename(path))

    monkeypatch.setattr(capture, "_trash", move)
    return bin_


def run_capture(*, meanwhile=lambda: None, cancellable=None):
    """Take a Shot, running ``meanwhile`` once the portal has failed."""
    loop = GLib.MainLoop()
    results = []
    lates = []

    def done(*result):
        results.append(result)
        loop.quit()

    def late():
        lates.append(True)
        GLib.timeout_add(30, lambda: bool(meanwhile()))

    take_shot(done, cancellable, late)
    if not results:
        loop.run()
    assert len(results) == 1
    return results[0], bool(lates)


def test_a_file_saved_after_the_portal_failed_becomes_the_shot(folder, trash):
    old = folder / "old.png"
    old.write_bytes(png_bytes(10, 10))
    raw = png_bytes(120, 80)
    new = folder / "new.png"

    (shot, error), late = run_capture(meanwhile=lambda: new.write_bytes(raw) and None)

    assert late and error is None
    assert shot.png == raw
    assert not new.exists()
    assert old.exists(), "a screenshot from before the Capture is not ours"
    # After Escape the file may be a screenshot taken for something else.
    assert (trash / "new.png").read_bytes() == raw, "it can be restored"


def test_a_late_file_stays_where_there_is_no_trash(folder, monkeypatch):
    new = folder / "new.png"

    def no_trash(_gfile):
        raise GLib.Error.new_literal(
            Gio.io_error_quark(), "no trash", Gio.IOErrorEnum.NOT_SUPPORTED
        )

    monkeypatch.setattr(capture, "_trash", no_trash)

    (shot, error), _late = run_capture(
        meanwhile=lambda: new.write_bytes(png_bytes(120, 80)) and None
    )

    assert shot is not None and error is None
    assert new.exists()


def test_a_half_written_file_is_not_read_yet(folder, trash):
    raw = png_bytes(120, 80)
    new = folder / "new.png"

    def write_in_two_steps():
        new.write_bytes(raw[:-6])
        GLib.timeout_add(60, lambda: new.write_bytes(raw) and None)

    (shot, _error), _late = run_capture(meanwhile=write_in_two_steps)

    assert shot.png == raw


def test_no_file_after_a_failure_ends_the_wait(folder):
    (shot, error), late = run_capture()
    assert late and shot is None
    assert error == "No screenshot was taken."


def test_a_cancelled_wait_leaves_the_file_alone(folder):
    cancellable = Gio.Cancellable()
    new = folder / "new.png"

    def cancel_then_save():
        cancellable.cancel()
        new.write_bytes(png_bytes(120, 80))

    result, _late = run_capture(meanwhile=cancel_then_save, cancellable=cancellable)

    assert result == (None, None)
    assert new.exists()


def test_other_portal_errors_are_reported_at_once(folder, monkeypatch):
    portal = FailingPortal(Gio.IOErrorEnum.NOT_FOUND)
    monkeypatch.setattr(capture, "_get_portal", lambda: portal)
    (shot, error), late = run_capture()
    assert not late and shot is None
    assert error == "Screenshot failed: Screenshot failed"
