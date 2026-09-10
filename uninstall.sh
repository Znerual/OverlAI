#!/usr/bin/env bash
# Remove the service and hotkey, restoring GNOME's application grid.
set -euo pipefail

CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/overlai"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
KEY_PATH=/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/overlai/
CAPTURE_KEY_PATH=/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/overlai-capture/
MEDIA_KEYS=org.gnome.settings-daemon.plugins.media-keys

say() { printf '\033[1m==>\033[0m %s\n' "$1"; }

say "Stopping the service"
systemctl --user disable --now overlai.service 2>/dev/null || true
rm -f "$UNIT_DIR/overlai.service"
systemctl --user daemon-reload

say "Removing the hotkey"
EXISTING=$(gsettings get $MEDIA_KEYS custom-keybindings)
CLEANED=$(printf '%s' "$EXISTING" \
  | sed -e "s|'$CAPTURE_KEY_PATH', ||" -e "s|, '$CAPTURE_KEY_PATH'||" -e "s|'$CAPTURE_KEY_PATH'||" \
        -e "s|'$KEY_PATH', ||" -e "s|, '$KEY_PATH'||" -e "s|'$KEY_PATH'||")
[[ "$CLEANED" == "[]" || "$CLEANED" == "@as []" ]] \
  && gsettings set $MEDIA_KEYS custom-keybindings "@as []" \
  || gsettings set $MEDIA_KEYS custom-keybindings "$CLEANED"

if [[ -f "$CONFIG_DIR/app-grid-binding.bak" ]]; then
  say "Restoring the application grid binding"
  gsettings set org.gnome.shell.keybindings toggle-application-view \
    "$(cat "$CONFIG_DIR/app-grid-binding.bak")"
  rm -f "$CONFIG_DIR/app-grid-binding.bak"
fi

say "Done. $CONFIG_DIR was left in place."
