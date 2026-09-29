# Resident daemon summoned by a thin client

On Wayland no application can grab a global hotkey for itself, so the Hotkey must be a GNOME custom keybinding that runs a command. Rather than have that command start the whole app, it launches a tiny Client that pokes a unix socket at `$XDG_RUNTIME_DIR/overlai.sock`, and a Daemon started at login holds the already-constructed Overlay and simply shows it.

## Considered Options

A one-shot process per invocation is far simpler and holds no memory when idle, but pays 150-400ms of Python and GTK startup on every press. The entire value of this tool is that summoning it feels like a reflex; a visible stutter each time is the difference between using it and forgetting it exists.

## Consequences

There is now a lifecycle to manage (systemd user service, restart-on-crash, `journalctl` for logs) and a socket protocol, however trivial. It also means the Daemon is alive to serve clipboard content — see ADR-0002, which depends on this.

A Daemon that is resident can also be swapped out, and then it answers a press in seconds. The Client waits up to 10s and sends the time it gave up at, and the Daemon drops any press it reaches after that time, so a press the Client reported as dropped never takes effect later. A press of the Summon or Listen hotkey that was sent before the previous press of the same Hotkey took effect is also dropped: it was a second press because nothing had appeared yet, and acting on it would hide the Overlay again, or stop the Listen that had just started.
