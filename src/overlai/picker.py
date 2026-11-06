"""Picking files to add as Documents, through the desktop portal.

The portal for the same reasons as a Capture (docs/adr/0005): it is GNOME's own
file chooser, it works on Wayland, and it answers on GLib's main loop instead
of blocking the UI thread. Raven's own file dialog runs zenity and waits.
"""

from collections.abc import Callable

from gi.repository import Gio, GLib, Xdp

from .capture import _get_portal


def pick_files(
    on_done: Callable[[list[str], str | None], None],
    cancellable: Gio.Cancellable | None = None,
) -> None:
    """Ask the portal for any number of files. Call on the GLib thread.

    ``on_done`` gets the local paths and an error message; a cancel is no
    paths and no error. No parent window is passed: Raven's window is not a
    GDK one, so there is no handle to export for it.
    """

    def finished(portal: Xdp.Portal, result: Gio.AsyncResult, _data=None) -> None:
        try:
            reply = portal.open_file_finish(result)
        except GLib.Error as error:
            if error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED):
                on_done([], None)
            else:
                on_done([], f"Could not open the file chooser: {error.message}")
            return
        uris = reply.unpack().get("uris", []) if reply is not None else []
        paths = [Gio.File.new_for_uri(uri).get_path() for uri in uris]
        on_done([path for path in paths if path], None)

    _get_portal().open_file(
        None,
        "Add files as Context",
        None,
        None,
        None,
        Xdp.OpenFileFlags.MULTIPLE,
        cancellable,
        finished,
        None,
    )
