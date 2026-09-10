"""The socket between the Client and the Daemon.

See docs/adr/0001-resident-daemon-with-thin-client.md: the Hotkey can only run
a command, so it runs something tiny that says one word down this socket.
"""

import os
import socket

COMMANDS = ("toggle", "show", "hide", "capture", "listen", "ping")


def socket_path() -> str:
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    if runtime_dir and os.path.isdir(runtime_dir):
        return os.path.join(runtime_dir, "overlai.sock")
    return f"/tmp/overlai-{os.getuid()}.sock"


def send(command: str, *, timeout: float = 2.0) -> str:
    """Send one command to the Daemon and return its reply.

    Raises OSError if no Daemon is listening.
    """
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(timeout)
        client.connect(socket_path())
        client.sendall(f"{command}\n".encode())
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
