# Raven

OverlAI draws its windows with [Raven](https://github.com/oscar-soirey/Raven),
a C GUI library with a Vulkan renderer and a generated Python binding.

Raven is not on PyPI and its API changes daily, so OverlAI builds it itself:

- `COMMIT` is the upstream commit OverlAI is pinned to.
- `patches/` are applied on top of it, in order, with `git am`.
- `build.sh` clones, patches and builds it, and leaves `libraven.so*` and
  `raven.py` in `build/raven/`, where `overlai.rv` looks for them
  (`$OVERLAI_RAVEN_DIR` overrides the location).

`install.sh` runs `build.sh`. To build by hand: `third_party/raven/build.sh`.

## Patches

- `0001-Rclipboard_set_html` adds `Rclipboard_set_html(text, html)`, which
  offers one content as both `text/html` and plain text (Wayland and X11).
  Raven's own clipboard is text only, and OverlAI's Copy depends on both
  formats: see `docs/adr/0002-dual-format-clipboard.md`. Worth sending
  upstream, after which this patch goes away.
- `0002-Wayland-start-libdecor-only-for-a-window-that-needs` makes Raven
  start libdecor only for a window that wants a title bar from it. Started
  unconditionally, it loaded its GTK plugin into the Daemon and asked the
  desktop portal for settings, blocking startup for up to 25 s when the
  portal was slow, although every OverlAI window draws its own header.
- `0003-Wayland-pace-frames-with-wl_surface.frame` stops Raven presenting
  with the driver's FIFO mode on Wayland and paces frames with the
  compositor's frame callbacks instead, on the UI thread with a 1 s limit.
  With NVIDIA's driver a FIFO present waits forever for a compositor that
  stopped answering (a window hidden right after a frame), which froze the
  Daemon on the next Show, tray Quit included. Worth sending upstream.
- `0004-Wayland-give-a-hidden-window-no-role-until-it-is-fir` gives a
  window created hidden its `xdg_toplevel` only when it is first shown.
  GNOME Shell counts a toplevel as a window before it has a buffer, so the
  Daemon's hidden Overlay put OverlAI in the dock at login until the first
  Show and Close dropped the role. Sent upstream as
  [Raven#220](https://github.com/oscar-soirey/Raven/pull/220).

## Moving the pin

Update `COMMIT`, run `build.sh`, and fix any patch that no longer applies
(`git am` stops on it in `build/raven-src`; regenerate it there with
`git format-patch`). Run the tests: they use Raven headless, so they need no
display.
