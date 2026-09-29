"""The resident Daemon: owns the Overlay, listens for the Client."""

import os
import signal
import time
from contextlib import suppress

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk

from . import ipc
from .config import CONFIG_PATH
from .ui import Overlay

APP_ID = "dev.overlai.OverlAI"


class OverlaiDaemon(Gtk.Application):
    def __init__(self, config_path: str = CONFIG_PATH):
        super().__init__(
            application_id=APP_ID, flags=Gio.ApplicationFlags.NON_UNIQUE
        )
        self.config_path = config_path
        self.overlay: Overlay | None = None
        self._service: Gio.SocketService | None = None
        self._readers: set[Gio.DataInputStream] = set()
        self._presses = ipc.PressFilter()

    def do_activate(self) -> None:
        if self.overlay is not None:
            return
        # Without this libadwaita's stylesheet is never installed, and the
        # settings window loses the boxed-list styling it exists for.
        Adw.init()
        # Built once and kept hidden, so a Hotkey press costs nothing but a
        # window map. The Daemon outlives every Show/Close cycle.
        self.overlay = Overlay(self, self.config_path)
        # Constructing the Overlay does no I/O; the catalog that backs the
        # vision guard, and whether a Listen can be offered at all, are both
        # learned once the Daemon is actually up.
        self.overlay.refresh_catalog()
        self.overlay.refresh_audio_status()
        self.hold()
        self._listen()
        self._handle_signals()

    def _handle_signals(self) -> None:
        """Quit on SIGTERM and SIGINT.

        GApplication's own handling calls release(), which our hold() cancels
        out: without this the daemon ignores SIGTERM entirely and every
        `systemctl stop` waits for the SIGKILL timeout.
        """
        for sig in (signal.SIGTERM, signal.SIGINT):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, self._on_signal)

    def _on_signal(self) -> bool:
        self.quit()
        return GLib.SOURCE_REMOVE

    def do_shutdown(self) -> None:
        # Withdraw the indicator: a lingering "listening" toast or tray icon
        # would outlive the process that meant it.
        if self.overlay is not None:
            # Order matters: end the Listen while the indicator is still up,
            # so there is never a moment of recording with nothing on screen.
            self.overlay.abandon_listen()
            self.overlay.close_indicator()
        # Leave no socket behind to be mistaken for a live daemon.
        if self._service is not None:
            self._service.stop()
            self._service.close()
        path = ipc.socket_path()
        if os.path.exists(path):
            with suppress(OSError):
                os.unlink(path)
        Gtk.Application.do_shutdown(self)

    def _listen(self) -> None:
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

    def _on_incoming(self, _service, connection: Gio.SocketConnection, _source) -> bool:
        # Read asynchronously: a blocking read here would freeze the Overlay
        # and every later Hotkey press for any client that connects without
        # sending a line.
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
        overlay = self.overlay
        if overlay is None:
            return "not ready"
        request = ipc.parse_request(line)
        refusal = self._presses.refusal(request, time.monotonic())
        if refusal is not None:
            return refusal
        command = request.command
        if command == "ping":
            return "pong"
        if command == "toggle":
            overlay.toggle()
        elif command == "show":
            overlay.show_overlay()
        elif command == "hide":
            overlay.set_visible(False)
        elif command == "capture":
            overlay.capture_and_show()
        elif command == "listen":
            overlay.listen_and_show()
        else:
            return f"unknown command: {command}"
        self._presses.settle(command, time.monotonic())
        return "ok"


def run(config_path: str = CONFIG_PATH) -> int:
    if ipc.daemon_is_running():
        print("overlai: a daemon is already running")
        return 1
    return OverlaiDaemon(config_path).run([])
