# 11. A Listen reaches backwards, so AudioAgent stays up

Date: 2026-09-10

## Status

Accepted

## Context

The moment you want a transcript is *after* something was said. A Listen that
starts recording when you press the key has already missed it.

AudioAgent gained a standby mode for this: capture with no session open, where
the last N seconds of each role sit in a ring buffer with nothing being
transcribed. A Listen begins with that Pre-roll and keeps going until stopped.

That only works if AudioAgent is already running. Starting it on demand and
having a Pre-roll are mutually exclusive: a process that is not running has
buffered nothing, and its cold start is a measured 5–13.5 s on top.

## Decision

AudioAgent runs from login as a systemd user unit with `Restart=always`, in
standby. OverlAI does not start it per Listen and does not control its capture.

The Pre-roll length lives in OverlAI's Preset (default 30 s) and is sent with
each `listen/start`; AudioAgent's ring is sized to the maximum it will serve.
One user-facing knob, in the place the user already edits settings.

## Consequences

- **The microphone is open from login, and 30 seconds of everything said near
  the machine is always in memory.** This is the feature, not a side effect. It
  is also why the indicator is not optional: something must be visible whenever
  audio is being held or a Listen is open.
- *(Superseded by [ADR-0012](0012-raven-draws-every-window.md): the tray now
  has a menu.)* The indicator shows **state only, with no menu**, which is
  less than was planned. AppIndicator3's `set_menu` takes a GTK3 `Gtk.Menu`, and GTK3 and
  GTK4 cannot both be loaded into one process, so a tray menu is unreachable
  without a GNOME Shell extension of our own. The hotkeys and the window are
  the interaction; the indicator only says what is happening.
- Capture sources are shared (AudioAgent ADR-0004), so holding them blocks no
  other application. Capturing a monitor does keep its sink un-suspended for as
  long as it is held, which with standby on means permanently.
- Idle cost is what AudioAgent measures at rest: ~2.5 GiB RSS, no GPU work, and
  no VAD while in standby. Models are not loaded until a Listen starts, which
  is what hides the 5–13.5 s load behind the recording rather than behind the
  answer.
- A restart empties the ring. A Listen shortly after one gets a shorter
  Pre-roll than asked for, so the Overlay reports the Pre-roll it actually
  received rather than the one it requested.
