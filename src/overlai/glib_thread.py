"""The GLib thread: the socket, the portal, the session bus and the desktop.

Raven runs its own loop on the UI thread and knows nothing of GLib. What still
needs a GLib main loop — the Client's socket, the screenshot portal, the
desktop's colour-scheme signal, notifications, Unix signals — runs on this
one thread, on GLib's default main context. Results go back to the UI with
``ui_call``; work goes the other way with :meth:`GLibThread.call`.
"""

import threading
from collections.abc import Callable

from gi.repository import GLib


class GLibThread:
    def __init__(self) -> None:
        self._loop = GLib.MainLoop()
        self._thread = threading.Thread(target=self._loop.run, name="glib", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def call(self, function: Callable, *args) -> None:
        """Run ``function(*args)`` on the GLib thread, soon. Safe from any thread."""

        def once() -> bool:
            function(*args)
            return GLib.SOURCE_REMOVE

        GLib.idle_add(once)

    def call_and_wait(self, function: Callable, *args, timeout: float = 5.0):
        """Run ``function(*args)`` on the GLib thread and return its result.

        For shutdown and for setting things up, never from a hot path: the UI
        stands still while it waits.
        """
        if threading.current_thread() is self._thread or not self._thread.is_alive():
            return function(*args)
        done = threading.Event()
        outcome: list = [None, None]

        def run() -> None:
            try:
                outcome[0] = function(*args)
            except Exception as error:
                outcome[1] = error
            finally:
                done.set()

        self.call(run)
        if not done.wait(timeout):
            raise TimeoutError(f"the GLib thread did not run {function!r}")
        if outcome[1] is not None:
            raise outcome[1]
        return outcome[0]

    def stop(self) -> None:
        if self._thread.is_alive():
            self._loop.quit()
            self._thread.join(timeout=2.0)
