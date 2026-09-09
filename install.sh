#!/usr/bin/env bash
# Install OverlAI: venv, systemd user service, and the Super+A hotkey.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/overlai"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
BINDING='<Super>a'
KEY_PATH=/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/overlai/
MEDIA_KEYS=org.gnome.settings-daemon.plugins.media-keys

say() { printf '\033[1m==>\033[0m %s\n' "$1"; }

# --- 1. Python environment -------------------------------------------------
# PyGObject cannot be pip-installed reliably, so the venv borrows it from the
# system interpreter rather than trying to build it.
say "Creating the virtualenv"
if ! command -v uv >/dev/null; then
  echo "uv is required: https://docs.astral.sh/uv/" >&2
  exit 1
fi
uv venv --python /usr/bin/python3 --system-site-packages "$REPO/.venv"
uv pip install --quiet --python "$REPO/.venv/bin/python" -e "$REPO"
"$REPO/.venv/bin/python" -c "import gi; gi.require_version('Gtk','4.0'); from gi.repository import Gtk" \
  || { echo "GTK4 Python bindings missing: sudo apt install python3-gi gir1.2-gtk-4.0" >&2; exit 1; }

# --- 2. Config file --------------------------------------------------------
mkdir -p "$CONFIG_DIR"
if [[ ! -f "$CONFIG_DIR/config.toml" ]]; then
  say "Writing $CONFIG_DIR/config.toml"
  "$REPO/.venv/bin/python" -c '
import os
from overlai.config import Config, save_config
save_config(Config(api_key=os.environ.get("LM_STUDIO_API_KEY", "")))
'
  [[ -n "${LM_STUDIO_API_KEY:-}" ]] \
    && say "Token copied from \$LM_STUDIO_API_KEY" \
    || say "No \$LM_STUDIO_API_KEY found: add api_key to the config or via the gear icon"
else
  say "Keeping the existing $CONFIG_DIR/config.toml"
fi

# --- 3. systemd user service ----------------------------------------------
say "Installing the systemd user service"
mkdir -p "$UNIT_DIR"
REPO="$REPO" python3 -c '
import os, sys
sys.stdout.write(open(sys.argv[1]).read().replace("__REPO__", os.environ["REPO"]))
' "$REPO/overlai.service.in" > "$UNIT_DIR/overlai.service"
systemctl --user daemon-reload
systemctl --user enable --now overlai.service

# --- 4. Hotkey -------------------------------------------------------------
# Super+A is GNOME's application grid; it cannot be shared, so we take it and
# stash the old value for uninstall.sh. See docs/adr/0004.
say "Binding $BINDING"
OLD_GRID=$(gsettings get org.gnome.shell.keybindings toggle-application-view)
if [[ "$OLD_GRID" != "@as []" && "$OLD_GRID" != "[]" ]]; then
  printf '%s\n' "$OLD_GRID" > "$CONFIG_DIR/app-grid-binding.bak"
  gsettings set org.gnome.shell.keybindings toggle-application-view "[]"
  say "Application grid unbound (restore with uninstall.sh)"
fi

# Append to the existing list rather than clobbering unrelated shortcuts.
EXISTING=$(gsettings get $MEDIA_KEYS custom-keybindings)
if [[ "$EXISTING" != *"$KEY_PATH"* ]]; then
  if [[ "$EXISTING" == "@as []" || "$EXISTING" == "[]" ]]; then
    gsettings set $MEDIA_KEYS custom-keybindings "['$KEY_PATH']"
  else
    gsettings set $MEDIA_KEYS custom-keybindings "${EXISTING%]}, '$KEY_PATH']"
  fi
fi
SCHEMA="$MEDIA_KEYS.custom-keybinding:$KEY_PATH"
gsettings set "$SCHEMA" name 'OverlAI'
gsettings set "$SCHEMA" command "'$REPO/.venv/bin/overlai' toggle"
gsettings set "$SCHEMA" binding "$BINDING"

# --- 5. Verify -------------------------------------------------------------
say "Checking the backend"
"$REPO/.venv/bin/overlai" check || true

printf '\n\033[1mDone.\033[0m Press %s to summon the overlay.\n' "$BINDING"
echo "Logs: journalctl --user -u overlai -f"
