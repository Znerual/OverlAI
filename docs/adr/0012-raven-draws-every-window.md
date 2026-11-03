# 12. Raven draws every window; GLib keeps a thread of its own

Date: 2026-11-03

## Status

Accepted. Supersedes [ADR-0009](0009-libadwaita-for-settings-only.md).

## Context

The Overlay was GTK4 with hand-written CSS, and the settings window was
libadwaita. The point of the Overlay is to look like glass, and GTK4 offers no
glass beyond an alpha on a background colour (ADR-0008).
[Raven](https://github.com/oscar-soirey/Raven), a C GUI library with a Vulkan
renderer, has glass as a material: a tint, a rim that catches the light, and a
shadow. It also has a native Wayland backend. In a side-by-side trial on GNOME
46 over a real desktop, its **frosted glass** looked best. The other styles
tried were clear and tinted glass, a macOS-26-style look, frosted glass over
Raven's own backdrop, and solid panels.

## Decision

- **Raven draws both windows**: the Overlay and the settings window. Two
  toolkits in one process are not an option: Raven runs its own loop. Keeping
  settings in GTK in a second process was the alternative. It was rejected for
  one toolkit, at the price of rebuilding the settings window
  (`settings.py`).
- **Raven is built, not installed.** It is not on PyPI and its API moves daily,
  so `third_party/raven/` pins one commit and carries our patches.
  `install.sh` builds it into `build/raven/`.
- **Our patch gives Raven a two-format clipboard** (`Rclipboard_set_html`).
  ADR-0002 depends on it, and Raven's own clipboard is text only. It is meant
  for upstream; once there, the patch goes away.
- **Two threads.** The main thread runs Raven and owns every widget. A second
  thread runs a GLib main loop for the Client's socket, the screenshot portal,
  the desktop's colour-scheme signal, notifications and Unix signals. Work
  crosses with `rv.ui_call` one way and `GLibThread.call` the other. Nothing
  on the GLib thread touches a widget.
- **Every window draws its own title bar** with Raven's `HeaderBar`
  (`R_WINDOW_CUSTOM_HEADER`). GNOME draws no title bars for applications, so
  an OS one would come from libdecor, whose GNOME plugin is GTK3. Our patch
  0002 makes Raven start libdecor only for a window that asks for it, so no
  toolkit but Raven is ever loaded.
- **Frosted glass is the default style.** The others stay selectable
  in Settings → Appearance.

## Consequences

- **Still no blur of the desktop.** ADR-0008's constraint is GNOME's, not
  GTK's. GNOME 46 does not support `ext-background-effect`, so Raven's request
  for blur falls back to plain transparency. The glass tints and rims what
  shows through, but does not blur it. The frame/Panel opacity split and the
  light clamp of ADR-0008 still apply.
- **No input methods on Wayland.** Raven handles compose and dead keys, but
  not `text-input-v3`, so IBus (CJK input, the emoji picker) does not reach
  any field.
- **No symbolic icons.** Raven has no icon theme, so the header buttons are
  words.
- **The settings window imitates GNOME** (Raven's GNOME and glass looks)
  rather than being libadwaita. The Undo after deleting a Preset is a toast
  of our own.
- **The tests need no display.** Raven runs headless with a null renderer, so
  the Overlay's scenario tests run anywhere.
- **GTK4 is gone from the process**, and with it the reason in ADR-0011 why
  the tray could have no menu. The tray is now a StatusNotifierItem spoken
  directly over D-Bus, with its menu served by libdbusmenu-glib. That is
  lighter than AppIndicator3, which would have wanted a GTK3 `Gtk.Menu`.
- **Raven needs a Vulkan driver**, and the build needs a C compiler, CMake
  and the X11, Wayland and xkbcommon headers.
- **Moving the pin is a deliberate act**: see `third_party/raven/README.md`.
