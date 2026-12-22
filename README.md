# OverlAI

A keyboard-summoned overlay for a remote LM Studio backend. Press **Super+A**,
your clipboard is already in the Context box, type a question, press Enter. The
answer streams in and lands back on your clipboard — as rich text for Word and
as raw Markdown for your editor.

Context can also be a screenshot, a transcript of what was just said — both
sides of the conversation, attributed to named speakers, reaching back thirty
seconds before you asked for it — or files: PDFs, text, code, images. Or all of
them at once.

## Install

```bash
./install.sh
```

That builds [Raven](third_party/raven/README.md), the GUI library the windows
are drawn with, creates the venv, installs the systemd user service, binds
Super+A, and offers to install [AudioAgent](#transcripts), which supplies
transcripts. Building Raven needs a C compiler and a few headers:

```bash
sudo apt install build-essential cmake git libx11-dev libwayland-dev \
  libxkbcommon-dev libvulkan1 python3-gi gir1.2-xdp-1.0
```
The first Preset expects LM Studio on this machine (`http://localhost:1234/v1`).
For a remote server, change its Base URL in the settings.

It reads `$LM_STUDIO_API_KEY` from your environment once and copies it into
the first Preset in `~/.config/overlai/config.toml`; after that the variable is
never read again, so it cannot leak to another Preset's Backend.

**Super+A is GNOME's application grid.** The installer unbinds it — see
[ADR-0004](docs/adr/0004-hotkey-takes-over-gnome-super-a.md). `./uninstall.sh`
puts it back. The app grid remains reachable by pressing Super and typing.

## Keys

| Key | Action |
| --- | --- |
| `Super+A` | Show the overlay, or hide it if visible. Your conversation survives. |
| `Super+Shift+A` | Screenshot straight into the overlay: the picker opens first, the window appears after with the shot attached. Cancel it and nothing appears at all. |
| `Super+Ctrl+Shift+A` | Start listening. Press again to stop; the overlay appears with the transcript attached. |
| `Enter` | Send the question |
| `Shift+Enter` | Newline inside the question |
| `Ctrl+Shift+S` | Take a screenshot as Context (same as the camera button) |
| `Ctrl+Shift+L` | Start or stop listening (same as the microphone button) |
| `Ctrl+O` | Add files as Context (same as the Add file button) |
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

One exception: GNOME sometimes reports a failure and saves the file anyway. The
overlay then takes the next file that appears within five seconds. Pressing
Escape in the picker looks the same, so that file could be a screenshot you took
for something else. It is therefore moved to the trash, where you can restore it.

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

## Files

**Add file** in the header opens GNOME's file chooser; pick as many as you
like. Or drag files from the file manager onto any part of the overlay. Each
file is listed with a Remove button.

- **PDFs** are read for their text, page by page. A scanned PDF has no text to
  read: take a screenshot of the page instead.
- **Text files** of any kind — notes, Markdown, code, CSV, JSON, logs — go in
  as they are.
- **Images** (PNG, JPEG, WebP, …) become the screenshot, with the same
  vision-model rule. There is one image at a time.

A file is read once, when you add it, and only its text is kept in memory.
Like a screenshot it goes with the question you attached it to
([ADR-0013](docs/adr/0013-a-document-travels-with-its-own-message.md)), but
being text it then stays in the conversation, so follow-ups can still refer to
it. Files over 500k characters are refused rather than cut short.

Dropping plain text (a selection from a browser, say) adds it to the Context
box.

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

## Transcripts

The microphone button starts a Listen. Press it again and the overlay comes back
with the transcript attached: one timeline, both sides of the conversation, each
turn named — and it **begins thirty seconds before you pressed it**.

That works because transcription is not OverlAI's job. It comes from
[AudioAgent](https://github.com/Znerual/AudioAgent), a separate service that
holds the microphone and the system output monitor, keeps the last thirty
seconds in memory, and transcribes on request with `faster-whisper` and
`pyannote`. It also owns the voice prints, so speakers arrive already named —
and clicking an unnamed one (`SPEAKER_03`) names the *voice*, permanently, so
every later recording recognises it.

Two things worth knowing before you turn it on:

- **Your microphone is open from login**, and the last thirty seconds of
  everything said near the machine is always in memory. That is what lets a
  transcript reach backwards. Nothing is transcribed or written until you ask.
  A tray icon shows the state at all times, and its menu shows the Overlay,
  takes a screenshot, starts or stops a Listen, opens settings and quits.
  Without an AppIndicator extension, notifications say when a Listen is
  running instead.
- OverlAI needs AudioAgent to be **running on the same machine** — it can only
  hear what that machine hears. Without it, the microphone button is hidden and
  nothing else changes.

The AudioAgent repository is not public at the moment; without access to it, the
installer skips this step. It also checks for a CUDA GPU with enough free memory and a Hugging Face
token with the [pyannote terms](https://hf.co/pyannote/speaker-diarization-community-1)
accepted — either `$HF_TOKEN` or the one `huggingface-cli login` cached — and
skips the whole step cleanly if any of these is missing. Install it later with
`OVERLAI_WITH_AUDIO=yes ./install.sh`, or point the installer at a checkout you
already have with `AUDIOAGENT_DIR=/path/to/AudioAgent`.

Once installed, AudioAgent runs as its own systemd user unit and OverlAI's unit
`Wants` it, so starting OverlAI starts AudioAgent and neither needs starting by
hand. If the microphone button is greyed out, AudioAgent is not answering on
`http://localhost:8110`: the button's tooltip says why, and
`systemctl --user status audioagent` says the rest.

The transcript panel is not editable: naming a speaker needs the voice print
behind each turn, so corrections belong in AudioAgent's own UI at
`http://localhost:8110`, which keeps the recording. See
[ADR-0010](docs/adr/0010-transcripts-come-from-audioagent.md) and
[ADR-0011](docs/adr/0011-a-listen-reaches-backwards.md).

## Settings

The gear icon. A **Preset** is one way of asking: a name, a base URL, an API
token, a model and quantization picked from that Backend's own list, a system
prompt, temperature, max tokens, and thinking on/off. Keep as many as you like
and pick one from the dropdown at the top of the Model page; **+** copies the
selected one, the bin deletes it, and every question goes to the selected one —
switching mid-conversation sends the follow-up, with its history, to the new
Preset. Shared by all Presets: colour scheme, glass, font sizes, and — under
Listening — the AudioAgent endpoint and how far back a transcript reaches.
A config from before Presets becomes one called "LM Studio". The model list comes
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

The windows are drawn with [Raven](https://github.com/oscar-soirey/Raven), built
by `install.sh` from a pinned commit (`third_party/raven/build.sh` rebuilds it;
see [ADR-0012](docs/adr/0012-raven-draws-every-window.md)). Raven runs
headless in the tests, so the Overlay's scenarios run without a display. Start with
[CONTEXT.md](CONTEXT.md) for the vocabulary and `docs/adr/` for the
decisions that would otherwise look arbitrary.

## Not included

No keystroke injection into other applications (that needs `ydotool` and root),
and no conversation history on disk — your clipboard often holds things that
should not end up in a file you forget about. Transcripts are the one
asymmetry: OverlAI's copy dies with the conversation, but AudioAgent archives
the recording on its own side, where you can search it later.
