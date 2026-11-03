"""The socket between the Client and the Daemon.

See docs/adr/0001-resident-daemon-with-thin-client.md: the Hotkey can only run
a command, so it runs something tiny that says one word down this socket.
"""

import math
import os
import socket
import time
from typing import NamedTuple

COMMANDS = ("toggle", "show", "hide", "capture", "listen", "ping")

# How long a Hotkey press waits for the Daemon. Long, because a Daemon that
# was swapped out answers in seconds, not milliseconds, and a press that gives
# up too early is a press that did nothing.
HOTKEY_TIMEOUT = 10.0

# Commands that flip state, so acting on a repeat undoes the press before it.
FLIPS = ("toggle", "listen")


class Request(NamedTuple):
    """One line from a Client: the command, when it was sent, and until when
    the Client is still waiting. Both times are ``time.monotonic()``, which on
    Linux is one clock for every process on the machine."""

    command: str
    sent: float | None = None
    deadline: float | None = None


def format_request(command: str, sent: float, deadline: float) -> str:
    return f"{command} {sent:.6f} {deadline:.6f}\n"


def parse_request(line: str) -> Request:
    """Read a Client's line. A bare command, from an older Client, carries no
    times and is always acted on."""
    parts = line.split()
    if not parts:
        return Request("")
    try:
        sent, deadline = (float(part) for part in parts[1:3])
    except ValueError:
        return Request(parts[0])
    return Request(parts[0], sent, deadline)


class PressFilter:
    """Which requests a Daemon that answers late should still act on.

    A Daemon stalled by swapping takes the queued presses all at once when it
    wakes. Acting on every one of them does two wrong things: a press the
    Client already reported as failed happens anyway, and several presses of
    the Summon hotkey cancel out, so the Overlay flashes and stays hidden.
    """

    def __init__(self) -> None:
        self._settled: dict[str, float] = {}

    def refusal(self, request: Request, now: float) -> str | None:
        """The reply for a request not to act on, or None to act on it."""
        if request.deadline is not None and now > request.deadline:
            # The Client has given up and said so; acting now would make it
            # a liar.
            return "expired"
        if (
            request.command in FLIPS
            and request.sent is not None
            and request.sent < self._settled.get(request.command, -math.inf)
        ):
            # Sent before the previous press of the same Hotkey took effect,
            # so it was pressed again for want of a response, not to undo it.
            return "repeat"
        return None

    def settle(self, command: str, now: float) -> None:
        """Record that ``command`` has just taken effect."""
        if command in FLIPS:
            self._settled[command] = now


def socket_path() -> str:
    # A second Daemon beside the installed one, for trying a branch out.
    explicit = os.environ.get("OVERLAI_SOCKET")
    if explicit:
        return explicit
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    if runtime_dir and os.path.isdir(runtime_dir):
        return os.path.join(runtime_dir, "overlai.sock")
    return f"/tmp/overlai-{os.getuid()}.sock"


def send(command: str, *, timeout: float = HOTKEY_TIMEOUT) -> str:
    """Send one command to the Daemon and return its reply.

    Raises TimeoutError if the Daemon does not answer in time, and the Daemon
    then drops the command rather than act on it late. Raises another OSError
    if no Daemon is listening.
    """
    sent = time.monotonic()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(timeout)
        client.connect(socket_path())
        client.sendall(format_request(command, sent, sent + timeout).encode())
        return client.recv(64).decode().strip()


def probe(timeout: float = 2.0) -> str:
    """Classify the Daemon as "alive", "busy" or "dead".

    The distinction matters: a Daemon whose main loop is momentarily blocked
    accepts the connection but does not answer. Calling that dead and
    unlinking its socket would leave two Daemons running, with the clipboard
    owned by the one the Hotkey no longer reaches.
    """
    try:
        return "alive" if send("ping", timeout=timeout) == "pong" else "busy"
    except TimeoutError:
        return "busy"
    except OSError:
        return "dead"


def daemon_is_running(timeout: float = 2.0) -> bool:
    return probe(timeout) != "dead"


def clear_stale_socket(timeout: float = 2.0) -> None:
    """Remove a socket file left behind by a Daemon that died."""
    path = socket_path()
    if os.path.exists(path) and probe(timeout) == "dead":
        os.unlink(path)
