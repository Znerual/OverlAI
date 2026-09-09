# OverlAI

A keyboard-summoned overlay for a remote LM Studio backend. Press **Super+A**,
your clipboard is already in the Context box, type a question, press Enter. The
answer streams in and lands back on your clipboard — as rich text for Word and
as raw Markdown for your editor.

## Install

```bash
./install.sh
```

That creates the venv, installs the systemd user service, and binds Super+A.
It reads `$LM_STUDIO_API_KEY` from your environment once and copies it into
`~/.config/overlai/config.toml`; the daemon itself never sees your `.bashrc`.

**Super+A is GNOME's application grid.** The installer unbinds it — see
[ADR-0004](docs/adr/0004-hotkey-takes-over-gnome-super-a.md). `./uninstall.sh`
puts it back. The app grid remains reachable by pressing Super and typing.

## Keys

| Key | Action |
| --- | --- |
| `Super+A` | Show the overlay, or hide it if visible. Your conversation survives. |
| `Enter` | Send the question |
| `Shift+Enter` | Newline inside the question |
| `Escape` | Cancel a streaming reply; press again to close and clear |
| Window close button | Close and clear |

Hiding with the hotkey keeps everything; **Escape or the close button clears**.
A hidden conversation left untouched for 30 minutes clears itself on the next
show, so the overlay never resurrects a stale thread.

The Context box is refilled from the clipboard on every show — unless the
clipboard is empty, in which case whatever you had stays put.

## Settings

The gear icon: model, quantization, base URL, API token, system prompt,
temperature, max tokens, thinking on/off, and font size. Everything lives in
`~/.config/overlai/config.toml` (mode 600, since it holds the token).

Thinking is **off** by default: `qwen3.8-27b` is a hybrid reasoning model, and
for clipboard work latency beats depth. When it is off, reasoning is suppressed
at the request level *and* filtered out of the stream, so it never reaches the
reply pane or your clipboard.

## Diagnosing

```bash
overlai check                       # is the backend reachable, is the model loaded
journalctl --user -u overlai -f     # daemon logs
systemctl --user restart overlai    # after editing the code
```

Anything copied from OverlAI lives only while the daemon does — that is how the
Wayland clipboard works, and it is why the daemon is resident rather than
one-shot ([ADR-0001](docs/adr/0001-resident-daemon-with-thin-client.md),
[ADR-0002](docs/adr/0002-dual-format-clipboard.md)).

## Development

```bash
# install.sh recreates .venv without dev deps, so add them back after running it
uv pip install --python .venv/bin/python -e '.[dev]'
.venv/bin/python -m pytest          # the pure logic: prompts, streaming, config, clipboard formats
```

The GTK layer (`ui.py`, `daemon.py`, `clipboard.py`) is deliberately thin and
untested; everything worth testing lives behind it. Start with
[CONTEXT.md](CONTEXT.md) for the vocabulary and `docs/adr/` for the four
decisions that would otherwise look arbitrary.

## Not included

No keystroke injection into other applications (that needs `ydotool` and root),
and no conversation history on disk — your clipboard often holds things that
should not end up in a file you forget about.
