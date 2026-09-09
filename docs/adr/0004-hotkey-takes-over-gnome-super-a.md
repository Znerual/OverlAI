# The installer unbinds GNOME's Super+A to claim it as the Hotkey

`<Super>a` is GNOME's default binding for the application grid (`org.gnome.shell.keybindings toggle-application-view`). A keybinding cannot be shared, so the installer clears that GNOME binding before registering the Hotkey. This was chosen deliberately over free combinations such as `<Super><Shift>a` or `<Ctrl><Alt>space`, because the single-modifier press is meaningfully faster to reach and the application grid remains available via Super followed by typing.

## Consequences

A future reader finding the app grid unresponsive should look here first. The uninstaller restores the original binding. The installer also appends to `org.gnome.settings-daemon.plugins.media-keys custom-keybindings` rather than overwriting it, since unrelated custom shortcuts already exist on this machine.
