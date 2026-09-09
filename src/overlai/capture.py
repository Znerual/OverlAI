"""Capture: obtaining a Shot through the desktop portal.

See docs/adr/0005-capture-through-the-desktop-portal.md. The portal opens
GNOME's own screenshot picker, so area selection across three monitors — one of
them fractionally scaled — is the compositor's problem rather than ours.
"""

from collections.abc import Callable
from contextlib import suppress

import gi

gi.require_version("Xdp", "1.0")
from gi.repository import Gio, GLib, Xdp

from .shot import Shot

# Downscaling only kicks in for absurd inputs; see ADR-0007.
_MAX_EDGE_WHEN_OVERSIZED = 2560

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
) -> None:
    """Ask the portal for an interactive screenshot.

    ``on_done`` is called on the main loop with either a Shot or an error
    message; both are None when the user simply cancelled, which is not a
    failure and should change nothing.

    No parent window is passed. The Overlay is hidden before a Capture, so its
    Wayland toplevel is unmapped and cannot be exported as a parent handle —
    attempting it makes GDK complain and the request never reaches the portal.
    GNOME's picker is shell-level and needs no parent anyway.
    """

    def finished(portal: Xdp.Portal, result: Gio.AsyncResult, _data=None) -> None:
        try:
            uri = portal.take_screenshot_finish(result)
        except GLib.Error as error:
            if error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED):
                on_done(None, None)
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


def _load_and_delete(uri: str) -> Shot:
    """Read the portal's file into memory, then remove it.

    A screenshot of your screen should not outlive the window that asked for
    it, and holding bytes rather than a path means the Shot cannot go missing
    between Capture and send.
    """
    gfile = Gio.File.new_for_uri(uri)
    _ok, contents, _etag = gfile.load_contents(None)
    # Not ours to insist on: some portal backends clean up after themselves.
    with suppress(GLib.Error):
        gfile.delete(None)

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
