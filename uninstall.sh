#!/usr/bin/env bash
# Remove the service and hotkey, restoring GNOME's application grid.
set -euo pipefail

CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/overlai"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
KEY_PATH=/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/overlai/
CAPTURE_KEY_PATH=/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/overlai-capture/
LISTEN_KEY_PATH=/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/overlai-listen/
MEDIA_KEYS=org.gnome.settings-daemon.plugins.media-keys
AUDIOAGENT_DIR=${AUDIOAGENT_DIR:-$HOME/.local/share/audioagent}

say() { printf '\033[1m==>\033[0m %s\n' "$1"; }

say "Stopping the service"
systemctl --user disable --now overlai.service 2>/dev/null || true
rm -f "$UNIT_DIR/overlai.service"
systemctl --user daemon-reload

say "Removing the hotkeys"
EXISTING=$(gsettings get $MEDIA_KEYS custom-keybindings)
CLEANED=$(printf '%s' "$EXISTING" \
  | sed -e "s|'$LISTEN_KEY_PATH', ||" -e "s|, '$LISTEN_KEY_PATH'||" -e "s|'$LISTEN_KEY_PATH'||" \
        -e "s|'$CAPTURE_KEY_PATH', ||" -e "s|, '$CAPTURE_KEY_PATH'||" -e "s|'$CAPTURE_KEY_PATH'||" \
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

# AudioAgent is a separate project with its own recordings and voice prints,
# so its service is stopped but nothing of its data is deleted here.
if [[ -f "$UNIT_DIR/audioagent.service" ]]; then
  say "Stopping AudioAgent"
  systemctl --user disable --now audioagent.service 2>/dev/null || true
  rm -f "$UNIT_DIR/audioagent.service"
  systemctl --user daemon-reload
  echo "    $AUDIOAGENT_DIR was left in place: it holds your recordings and"
  echo "    speaker voice prints. Remove it by hand if you want them gone."
fi

say "Done. $CONFIG_DIR was left in place."
