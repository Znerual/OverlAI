# Capture goes through the desktop portal, not GNOME Shell's own API

A Shot is obtained by calling `org.freedesktop.portal.Screenshot` with
`interactive=true` (via libportal), which opens the same picker GNOME gives you
for Print Screen: area selection by default, window and full-screen alongside.

## Considered Options

`org.gnome.Shell.Screenshot`'s `SelectArea` + `ScreenshotArea` would work with
one fewer indirection, but it is GNOME-specific and semi-deprecated. Drawing our
own selection overlay is not an option at all: on Wayland an application can
neither position a window across outputs nor read the screen, so it would still
need one of the D-Bus paths underneath.

The deciding factor is coordinates. This machine runs three monitors, one of
them fractionally scaled (DP-5 at 1.25), so the shell's selection rectangle is
in logical pixels while the resulting image is in physical ones. Letting the
compositor do the cropping means that conversion is never ours to get wrong.
