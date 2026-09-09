# Resident daemon summoned by a thin client

On Wayland no application can grab a global hotkey for itself, so the Hotkey must be a GNOME custom keybinding that runs a command. Rather than have that command start the whole app, it launches a tiny Client that pokes a unix socket at `$XDG_RUNTIME_DIR/overlai.sock`, and a Daemon started at login holds the already-constructed Overlay and simply shows it.

## Considered Options

A one-shot process per invocation is far simpler and holds no memory when idle, but pays 150-400ms of Python and GTK startup on every press. The entire value of this tool is that summoning it feels like a reflex; a visible stutter each time is the difference between using it and forgetting it exists.

## Consequences

There is now a lifecycle to manage (systemd user service, restart-on-crash, `journalctl` for logs) and a socket protocol, however trivial. It also means the Daemon is alive to serve clipboard content — see ADR-0002, which depends on this.
