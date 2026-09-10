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
| `Super+Shift+A` | Screenshot straight into the overlay: the picker opens first, the window appears after with the shot attached. Cancel it and nothing appears at all. |
| `Enter` | Send the question |
| `Shift+Enter` | Newline inside the question |
| `Ctrl+Shift+S` | Take a screenshot as Context (same as the camera button) |
| `Escape` | Cancel a streaming reply; press again to close and clear |
| Window close button | Close and clear |

Hiding with the hotkey keeps everything; **Escape or the close button clears**.
A hidden conversation left untouched for 30 minutes clears itself on the next
show, so the overlay never resurrects a stale thread.

The Context box is refilled from the clipboard on every show — unless the
clipboard is empty, in which case whatever you had stays put.

## Screenshots

The camera button in the header bar hides the overlay and opens GNOME's own
screenshot picker — area selection by default, window and full screen alongside.
Draw a region and the overlay comes back with a thumbnail attached; ✕ discards
it. It goes to the model alongside whatever text is in the Context box, so you
can paste a config file *and* show the error dialog complaining about it.

The screenshot is held in memory only: the portal's file is deleted as soon as
it's read, and nothing is written to disk.

Two things worth knowing. A full-screen grab costs about 4100 prompt tokens and
~8s of prefill before the first token arrives — roughly four times an area grab,
so selecting a region is faster as well as tidier. And a screenshot travels with
the question you attached it to, not with the whole conversation
([ADR-0006](docs/adr/0006-a-shot-travels-with-its-own-message.md)): capture
again for a follow-up about a different image.

Only vision models can read a screenshot. The settings picker says which is
which and whether the model is currently loaded, and sending an image to a
text-only model is refused before the request goes out rather than answered
from the text alone.

## Appearance

The overlay is translucent: a see-through frame with near-solid panels behind
the text. There is no blur — GNOME 46 gives ordinary applications no
backdrop-blur API — so the glass is spent on the frame and the gaps while every
piece of text sits on a surface it can be read against
([ADR-0008](docs/adr/0008-glass-without-blur.md)).

The gear icon controls it: **colour scheme** (follow the system, dark, or
light), **glass** from 0.5 to 1.0 where 1.0 is an ordinary opaque window, and
two text sizes — interface and text. A light scheme clamps the glass at 0.75,
because light glass over a white page has no edges. Switching your desktop
between light and dark re-themes a running overlay immediately.

The two text sizes are seeded from your GNOME font settings on first run, so the
sliders are an override rather than a correction.

## Settings

The gear icon: model, quantization, base URL, API token, system prompt,
temperature, max tokens, thinking on/off, and font size. The model list comes
from LM Studio's `/api/v0/models`, which reports image support and which
weights are resident; on any other OpenAI-compatible server it falls back to
`/v1/models` and simply says image support is unknown. Everything lives in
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
