"""Capture: obtaining a Shot through the desktop portal.

See docs/adr/0005-capture-through-the-desktop-portal.md. The portal opens
GNOME's own screenshot picker, so area selection across three monitors — one of
them fractionally scaled — is the compositor's problem rather than ours.
"""

import gettext
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

import gi

gi.require_version("Xdp", "1.0")
from gi.repository import Gio, GLib, Xdp

from .shot import Shot

# Downscaling only kicks in for absurd inputs; see ADR-0007.
_MAX_EDGE_WHEN_OVERSIZED = 2560

# How long a screenshot may still arrive after the portal reported a failure,
# and how often to look. Encoding a dense 4K grab takes GNOME Shell 2 to 3 s.
_LATE_SECONDS = 5.0
_LATE_POLL_MS = 50

# The last chunk of every PNG: without it the file is still being written.
_PNG_END = b"IEND\xaeB`\x82"

_portal: Xdp.Portal | None = None


def _get_portal() -> Xdp.Portal:
    global _portal
    if _portal is None:
        # Documented to return NULL when there is no session bus or no
        # xdg-desktop-portal; left unchecked that surfaces as an
        # AttributeError swallowed inside a GTK signal handler.
        _portal = Xdp.Portal.new()
        if _portal is None:
            raise RuntimeError(
                "no desktop portal available — is xdg-desktop-portal running?"
            )
    return _portal


def take_shot(
    on_done: Callable[[Shot | None, str | None], None],
    cancellable: Gio.Cancellable | None = None,
    on_late: Callable[[], None] | None = None,
) -> None:
    """Ask the portal for an interactive screenshot.

    ``on_done`` is called on the main loop with either a Shot or an error
    message; both are None when the user simply cancelled, which is not a
    failure and should change nothing.

    No parent window is passed. The Overlay is hidden before a Capture, so its
    Wayland toplevel is unmapped and cannot be exported as a parent handle —
    attempting it makes GDK complain and the request never reaches the portal.
    GNOME's picker is shell-level and needs no parent anyway.

    GNOME Shell 46 reports a failure whenever encoding the PNG outlasts the
    picker's 200 ms closing animation, and saves the file regardless. Escape in
    the picker looks exactly the same from here. So on a failure ``on_late`` is
    called at once, the screenshots folder is watched for a few seconds, and
    ``on_done`` follows with whatever turned up. After Escape that may be a
    screenshot the user took for something else, and nothing in the file tells
    the two apart, so a late file goes to the trash instead of being deleted.
    """
    folder = _screenshots_folder()
    before = _pngs(folder)

    def finished(portal: Xdp.Portal, result: Gio.AsyncResult, _data=None) -> None:
        try:
            uri = portal.take_screenshot_finish(result)
        except GLib.Error as error:
            if error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED):
                on_done(None, None)
            elif error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.FAILED):
                if on_late is not None:
                    on_late()
                _await_late_file(folder, before, on_done, cancellable)
            else:
                on_done(None, f"Screenshot failed: {error.message}")
            return
        if not uri:
            on_done(None, None)
            return
        try:
            on_done(_load_and_delete(uri), None)
        except Exception as error:
            # on_done must always run: the caller has hidden its window and is
            # waiting for this to give control back.
            on_done(None, f"Could not read the screenshot: {error}")

    _get_portal().take_screenshot(
        None, Xdp.ScreenshotFlags.INTERACTIVE, cancellable, finished, None
    )


def _screenshots_folder() -> Path:
    """Where GNOME Shell saves screenshots; it translates the folder's name."""
    pictures = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES)
    shell = gettext.translation("gnome-shell", "/usr/share/locale", fallback=True)
    return Path(pictures or GLib.get_home_dir()) / shell.gettext("Screenshots")


def _pngs(folder: Path) -> set[Path]:
    # A folder that does not exist yet simply holds nothing.
    return set(folder.glob("*.png"))


def _await_late_file(
    folder: Path,
    before: set[Path],
    on_done: Callable[[Shot | None, str | None], None],
    cancellable: Gio.Cancellable | None,
) -> None:
    """Watch ``folder`` for a PNG that was not there before the Capture."""
    deadline = time.monotonic() + _LATE_SECONDS

    def poll() -> bool:
        if cancellable is not None and cancellable.is_cancelled():
            on_done(None, None)
            return GLib.SOURCE_REMOVE
        try:
            for path in sorted(_pngs(folder) - before):
                if path.read_bytes().endswith(_PNG_END):
                    on_done(_load_and_trash(path.as_uri()), None)
                    return GLib.SOURCE_REMOVE
        except Exception as error:
            on_done(None, f"Could not read the screenshot: {error}")
            return GLib.SOURCE_REMOVE
        if time.monotonic() >= deadline:
            on_done(None, "No screenshot was taken.")
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    GLib.timeout_add(_LATE_POLL_MS, poll)


def _load_and_delete(uri: str) -> Shot:
    """Read the portal's file into memory, then remove it.

    A screenshot of your screen should not outlive the window that asked for
    it, and holding bytes rather than a path means the Shot cannot go missing
    between Capture and send.
    """
    gfile = Gio.File.new_for_uri(uri)
    shot = _load(gfile)
    # Not ours to insist on: some portal backends clean up after themselves.
    with suppress(GLib.Error):
        gfile.delete(None)
    return shot


def _load_and_trash(uri: str) -> Shot:
    """Read a file that may not be ours, and remove it so it can be restored.

    Where there is no trash, the file stays: clutter is better than losing a
    screenshot the user took for another purpose.
    """
    gfile = Gio.File.new_for_uri(uri)
    shot = _load(gfile)
    with suppress(GLib.Error):
        _trash(gfile)
    return shot


def _trash(gfile: Gio.File) -> None:
    gfile.trash(None)


def _load(gfile: Gio.File) -> Shot:
    _ok, contents, _etag = gfile.load_contents(None)
    shot = Shot.from_png(bytes(contents))
    return _downscale(shot) if shot.is_oversized else shot


def _downscale(shot: Shot) -> Shot:
    """Shrink a Shot that is absurdly large, keeping the aspect ratio."""
    from gi.repository import GdkPixbuf

    stream = Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(shot.png))
    pixbuf = GdkPixbuf.Pixbuf.new_from_stream(stream, None)
    scale = _MAX_EDGE_WHEN_OVERSIZED / max(pixbuf.get_width(), pixbuf.get_height())
    if scale >= 1:
        return shot
    scaled = pixbuf.scale_simple(
        max(1, int(pixbuf.get_width() * scale)),
        max(1, int(pixbuf.get_height() * scale)),
        GdkPixbuf.InterpType.BILINEAR,
    )
    _ok, buffer = scaled.save_to_bufferv("png", [], [])
    resized = Shot.from_png(bytes(buffer))
    # Keep whichever is smaller. Requiring the resize to land under the cap
    # would throw away a genuine improvement on an image too noisy to ever
    # compress that far.
    return resized if resized.size_bytes < shot.size_bytes else shot
