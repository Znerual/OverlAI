"""Raven, the toolkit OverlAI draws with, and the one thread it lives on.

Raven is not on PyPI: third_party/raven/build.sh builds it, at a pinned commit
plus our patches, into build/raven/. ``$OVERLAI_RAVEN_DIR`` points elsewhere.

Every Raven call must happen on the UI thread, the one that called
:func:`start`. Worker threads, and the GLib thread that owns the socket and
the portal, hand work over with :func:`ui_call`.
"""

import ctypes
import os
import queue
import sys
from collections.abc import Callable
from pathlib import Path

APP_ID = "dev.overlai.OverlAI"


def raven_dir() -> Path:
    explicit = os.environ.get("OVERLAI_RAVEN_DIR")
    if explicit:
        return Path(explicit)
    return Path(__file__).resolve().parents[2] / "build" / "raven"


def _load():
    where = raven_dir()
    if not (where / "raven.py").exists():
        raise ImportError(
            f"Raven is not built in {where}: run third_party/raven/build.sh"
        )
    os.environ.setdefault("RAVEN_LIBRARY", str(where / "libraven.so"))
    if str(where) not in sys.path:
        sys.path.insert(0, str(where))
    import raven

    return raven


r = _load()

# ---------------------------------------------------------------- the UI thread

# One C callback for the life of the process, draining a queue. The binding
# keeps every Python callable it is handed alive for good, so posting a fresh
# lambda per call would leak one closure for every streamed token.
_pending: queue.SimpleQueue = queue.SimpleQueue()


def _drain(_user_data) -> None:
    while True:
        try:
            function, args = _pending.get_nowait()
        except queue.Empty:
            return
        try:
            function(*args)
        except Exception:
            # One failing hand-over must not take the rest of the queue, or
            # the UI loop, down with it.
            sys.excepthook(*sys.exc_info())


_DRAIN = r.RTaskCallback(r._adapt_RTaskCallback(_drain))


def ui_call(function: Callable, *args) -> None:
    """Run ``function(*args)`` on the UI thread, soon. Safe from any thread."""
    _pending.put((function, args))
    r._lib.Rtask_post(_DRAIN, None)


def start(*, headless: bool = False) -> None:
    """Start Raven on the calling thread, which becomes the UI thread.

    Headless runs with no window system and no GPU: the tests use it, so they
    need no display.
    """
    desc = r.RInitDesc()
    desc.app_name = APP_ID.encode()
    if headless:
        desc.backend = r.R_BACKEND_NULL
        desc.headless = 1
    else:
        desc.backend = r.R_BACKEND_VULKAN
    if not r.Rinit_ex(desc):
        raise RuntimeError("Raven could not start (no Vulkan driver?)")


def color(hex_rgb: str, alpha: float = 1.0) -> tuple[float, float, float, float]:
    """'#rrggbb' as the four floats Raven takes."""
    value = hex_rgb.lstrip("#")
    red, green, blue = (int(value[i : i + 2], 16) / 255 for i in (0, 2, 4))
    return red, green, blue, alpha


__all__ = ["APP_ID", "color", "ctypes", "r", "start", "ui_call"]
