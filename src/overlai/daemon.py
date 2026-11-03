"""The resident Daemon: owns the Overlay, listens for the Client.

Two threads. The main thread runs Raven and owns every window. The GLib
thread owns the Client's socket, Unix signals and everything else that needs
a GLib main loop; it hands presses to the UI thread and never touches a
widget itself.
"""

import os
import signal
import time
from contextlib import suppress

from gi.repository import Gio, GLib

from . import ipc, trace
from .config import CONFIG_PATH
from .glib_thread import GLibThread
from .rv import r, start, ui_call


class SocketServer:
    """The Client's socket. Lives on the GLib thread."""

    def __init__(self, overlay):
        self.overlay = overlay
        self._service: Gio.SocketService | None = None
        self._readers: set[Gio.DataInputStream] = set()
        self._presses = ipc.PressFilter()

    def listen(self) -> None:
        ipc.clear_stale_socket()
        path = ipc.socket_path()
        service = Gio.SocketService.new()
        try:
            service.add_address(
                Gio.UnixSocketAddress.new(path),
                Gio.SocketType.STREAM,
                Gio.SocketProtocol.DEFAULT,
                None,
            )
        except GLib.Error as error:
            raise SystemExit(
                f"overlai: cannot listen on {path}: {error.message}"
            ) from error
        service.connect("incoming", self._on_incoming)
        service.start()
        self._service = service

    def stop(self) -> None:
        # Leave no socket behind to be mistaken for a live daemon.
        if self._service is not None:
            self._service.stop()
            self._service.close()
        path = ipc.socket_path()
        if os.path.exists(path):
            with suppress(OSError):
                os.unlink(path)

    def _on_incoming(self, _service, connection: Gio.SocketConnection, _source) -> bool:
        # Read asynchronously: a blocking read here would stall every later
        # Hotkey press for any client that connects without sending a line.
        reader = Gio.DataInputStream.new(connection.get_input_stream())
        self._readers.add(reader)
        reader.read_line_async(GLib.PRIORITY_DEFAULT, None, self._on_line, connection)
        return True

    def _on_line(self, reader: Gio.DataInputStream, result, connection) -> None:
        self._readers.discard(reader)
        try:
            line, _length = reader.read_line_finish_utf8(result)
        except GLib.Error:
            return
        reply = self._dispatch((line or "").strip())
        # The Client may have given up already; that is its business.
        with suppress(GLib.Error):
            connection.get_output_stream().write_all(f"{reply}\n".encode(), None)

    def _dispatch(self, line: str) -> str:
        request = ipc.parse_request(line)
        trace.press(request.command)
        refusal = self._presses.refusal(request, time.monotonic())
        if refusal is not None:
            return refusal
        command = request.command
        if command == "ping":
            return "pong"
        overlay = self.overlay
        actions = {
            "toggle": overlay.toggle,
            "show": overlay.show_overlay,
            "hide": lambda: overlay.set_visible(False),
            "capture": overlay.capture_and_show,
            "listen": overlay.listen_and_show,
        }
        action = actions.get(command)
        if action is None:
            return f"unknown command: {command}"
        # Acted on by the UI thread at its next frame; the Client only needs
        # to know the press was accepted.
        ui_call(lambda: (trace.mark(f"ui: {command} starts"), action()))
        self._presses.settle(command, time.monotonic())
        return "ok"


def _quit_on_signals() -> None:
    """On the GLib thread: quit on SIGTERM and SIGINT.

    Without this every `systemctl stop` waits for the SIGKILL timeout, and the
    shutdown below — which ends an open Listen — never runs.
    """

    def on_signal() -> bool:
        r.Rquit(0)
        return GLib.SOURCE_REMOVE

    for sig in (signal.SIGTERM, signal.SIGINT):
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, on_signal)


def run(config_path: str = CONFIG_PATH) -> int:
    if ipc.daemon_is_running():
        print("overlai: a daemon is already running")
        return 1

    from .ui import Overlay

    start()
    glib = GLibThread()
    glib.start()
    # Built once and kept hidden, so a Hotkey press costs nothing but a
    # window map. The Daemon outlives every Show/Close cycle.
    overlay = Overlay(glib, config_path)
    server = SocketServer(overlay)
    glib.call_and_wait(server.listen)
    glib.call_and_wait(_quit_on_signals)
    # Constructing the Overlay does no I/O; the catalog that backs the vision
    # guard, and whether a Listen can be offered at all, are both learned
    # once the Daemon is actually up.
    overlay.refresh_catalog()
    overlay.refresh_audio_status()
    glib.call(overlay.start_indicator)

    try:
        while r.Rwait_frame(-1.0):
            pass
    finally:
        # Order matters: end the Listen while the indicator is still up, so
        # there is never a moment of recording with nothing on screen.
        overlay.abandon_listen()
        overlay.close_indicator()
        with suppress(Exception):
            glib.call_and_wait(server.stop)
        glib.stop()
        r.Rshutdown()
    return 0
