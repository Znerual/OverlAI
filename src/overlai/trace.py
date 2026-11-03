"""Timing of one Hotkey press, for finding where a slow Show spends its time.

Off unless ``OVERLAI_TRACE`` is set. Each line goes to stderr (the journal,
under systemd) with the milliseconds since the press arrived on the socket:

    systemctl --user set-environment OVERLAI_TRACE=1
    systemctl --user restart overlai
    journalctl --user -u overlai -f
"""

import os
import sys
import threading
import time

ENABLED = bool(os.environ.get("OVERLAI_TRACE"))
_lock = threading.Lock()
_start = 0.0


def press(command: str) -> None:
    """A press arrived: the clock starts here."""
    global _start
    if not ENABLED:
        return
    with _lock:
        _start = time.monotonic()
    mark(f"press {command}")


def mark(event: str) -> None:
    if not ENABLED:
        return
    with _lock:
        elapsed = (time.monotonic() - _start) * 1000 if _start else 0.0
    print(f"[trace] +{elapsed:7.1f} ms  {event}", file=sys.stderr, flush=True)
