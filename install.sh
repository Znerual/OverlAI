#!/usr/bin/env bash
# Install OverlAI: venv, systemd user service, the Super+A hotkey, and
# optionally AudioAgent, the service that supplies transcripts.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/overlai"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
BINDING='<Super>a'
CAPTURE_BINDING='<Super><Shift>a'
LISTEN_BINDING='<Super><Control><Shift>a'
KEY_PATH=/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/overlai/
CAPTURE_KEY_PATH=/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/overlai-capture/
LISTEN_KEY_PATH=/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/overlai-listen/
MEDIA_KEYS=org.gnome.settings-daemon.plugins.media-keys

# AudioAgent supplies transcripts. Pinned to a tag, never a branch: OverlAI's
# install must not change because a commit landed upstream.
AUDIOAGENT_REPO=${AUDIOAGENT_REPO:-https://github.com/Znerual/AudioAgent.git}
AUDIOAGENT_REF=${AUDIOAGENT_REF:-v0.2.0}
AUDIOAGENT_DIR=${AUDIOAGENT_DIR:-$HOME/.local/share/audioagent}
# Whisper large-v3-turbo plus a pyannote pipeline measure ~3.4 GiB resident.
AUDIOAGENT_MIN_VRAM_MIB=${AUDIOAGENT_MIN_VRAM_MIB:-5000}
HF_TOKEN_CACHE="${HF_HOME:-$HOME/.cache/huggingface}/token"

say() { printf '\033[1m==>\033[0m %s\n' "$1"; }

# --- 1. Raven ---------------------------------------------------------------
# The windows are drawn with Raven, a C library that is not on PyPI yet, so it
# is built here at the commit third_party/raven/COMMIT pins, plus our patches.
# See third_party/raven/README.md.
say "Building Raven"
missing=()
for tool in git cmake cc; do
  command -v "$tool" >/dev/null || missing+=("$tool")
done
for header in X11/Xlib.h wayland-client.h xkbcommon/xkbcommon.h; do
  [[ -e "/usr/include/$header" ]] || missing+=("$header")
done
if [[ ! -e /usr/lib/x86_64-linux-gnu/libvulkan.so.1 && ! -e /usr/lib/libvulkan.so.1 ]] \
   && ! ldconfig -p 2>/dev/null | grep -q 'libvulkan\.so\.1'; then
  missing+=("libvulkan.so.1")
fi
if (( ${#missing[@]} )); then
  echo "Raven needs: ${missing[*]}" >&2
  echo "    sudo apt install build-essential cmake git libx11-dev libwayland-dev libxkbcommon-dev libvulkan1" >&2
  exit 1
fi
"$REPO/third_party/raven/build.sh"

# --- 2. Python environment -------------------------------------------------
# PyGObject cannot be pip-installed reliably, so the venv borrows it from the
# system interpreter rather than trying to build it. GTK itself is no longer
# needed: GLib still runs the socket, the screenshot portal and the desktop
# settings, on a thread of its own.
say "Creating the virtualenv"
if ! command -v uv >/dev/null; then
  echo "uv is required: https://docs.astral.sh/uv/" >&2
  exit 1
fi
# --clear so a re-run is an install, not an error: `uv venv` refuses an
# existing venv, and the installer has to be runnable after every update.
uv venv --clear --python /usr/bin/python3 --system-site-packages "$REPO/.venv"
uv pip install --quiet --python "$REPO/.venv/bin/python" -e "$REPO"
"$REPO/.venv/bin/python" - <<'PROBE' || { echo "Missing GObject bindings: sudo apt install python3-gi gir1.2-xdp-1.0 gir1.2-gdkpixbuf-2.0" >&2; exit 1; }
import gi
gi.require_version("Xdp", "1.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gio, GLib, Xdp, GdkPixbuf
PROBE
"$REPO/.venv/bin/python" -c 'import overlai.rv' \
  || { echo "Raven was built but does not load; see the error above" >&2; exit 1; }

# --- 3. Config file --------------------------------------------------------
mkdir -p "$CONFIG_DIR"
if [[ ! -f "$CONFIG_DIR/config.toml" ]]; then
  say "Writing $CONFIG_DIR/config.toml"
  "$REPO/.venv/bin/python" -c '
import os
from overlai.config import Config, Preset, save_config
from overlai.desktop import desktop_font_sizes
ui, text = desktop_font_sizes(Config.ui_font_size, Config.text_font_size)
save_config(Config(
    presets=[Preset(api_key=os.environ.get("LM_STUDIO_API_KEY", ""))],
    ui_font_size=ui,
    text_font_size=text,
))
print(f"    interface {ui}pt, text {text}pt (from your desktop settings)")
'
  [[ -n "${LM_STUDIO_API_KEY:-}" ]] \
    && say "Token copied from \$LM_STUDIO_API_KEY" \
    || say "No \$LM_STUDIO_API_KEY found: set the API token via the gear icon"
else
  say "Keeping the existing $CONFIG_DIR/config.toml"
fi

# --- 4. systemd user service ----------------------------------------------
say "Installing the systemd user service"
mkdir -p "$UNIT_DIR"
REPO="$REPO" python3 -c '
import os, sys
sys.stdout.write(open(sys.argv[1]).read().replace("__REPO__", os.environ["REPO"]))
' "$REPO/overlai.service.in" > "$UNIT_DIR/overlai.service"
systemctl --user daemon-reload
systemctl --user enable --now overlai.service

# --- 5. Hotkey -------------------------------------------------------------
# Super+A is GNOME's application grid; it cannot be shared, so we take it and
# stash the old value for uninstall.sh. See docs/adr/0004.
say "Binding $BINDING, $CAPTURE_BINDING and $LISTEN_BINDING"
OLD_GRID=$(gsettings get org.gnome.shell.keybindings toggle-application-view)
if [[ "$OLD_GRID" != "@as []" && "$OLD_GRID" != "[]" ]]; then
  printf '%s\n' "$OLD_GRID" > "$CONFIG_DIR/app-grid-binding.bak"
  gsettings set org.gnome.shell.keybindings toggle-application-view "[]"
  say "Application grid unbound (restore with uninstall.sh)"
fi

# Append to the existing list rather than clobbering unrelated shortcuts.
register_binding() {  # path, name, command, binding
  local path="$1" name="$2" command="$3" binding="$4"
  local existing
  existing=$(gsettings get $MEDIA_KEYS custom-keybindings)
  if [[ "$existing" != *"$path"* ]]; then
    if [[ "$existing" == "@as []" || "$existing" == "[]" ]]; then
      gsettings set $MEDIA_KEYS custom-keybindings "['$path']"
    else
      gsettings set $MEDIA_KEYS custom-keybindings "${existing%]}, '$path']"
    fi
  fi
  local schema="$MEDIA_KEYS.custom-keybinding:$path"
  gsettings set "$schema" name "$name"
  # A GVariant value starting with a quote makes the rest trailing garbage,
  # so the shell-quoted command is wrapped in a double-quoted literal.
  gsettings set "$schema" command "\"$command\""
  gsettings set "$schema" binding "$binding"
}

register_binding "$KEY_PATH" 'OverlAI' \
  "'$REPO/.venv/bin/overlai' toggle" "$BINDING"
register_binding "$CAPTURE_KEY_PATH" 'OverlAI screenshot' \
  "'$REPO/.venv/bin/overlai' capture" "$CAPTURE_BINDING"
register_binding "$LISTEN_KEY_PATH" 'OverlAI listen' \
  "'$REPO/.venv/bin/overlai' listen" "$LISTEN_BINDING"

# --- 6. AudioAgent (optional) ---------------------------------------------
# Transcripts come from AudioAgent, which needs a CUDA GPU, a Hugging Face
# token with the pyannote terms accepted, and multi-gigabyte model downloads.
# Every prerequisite is checked before anything is written, so a machine that
# cannot run it ends up with no half-installed service rather than a broken
# one. OverlAI itself is unaffected either way: the microphone button is simply
# hidden. See docs/adr/0010-transcripts-come-from-audioagent.md.
install_audioagent() {
  local reason=""
  command -v uv >/dev/null || reason="uv is not installed"
  [[ -z "$reason" ]] && ! command -v git >/dev/null && reason="git is not installed"
  if [[ -z "$reason" ]] && ! command -v nvidia-smi >/dev/null; then
    reason="no NVIDIA GPU (nvidia-smi is not installed)"
  fi
  if [[ -z "$reason" ]]; then
    local free
    # || true: under errexit a driver mismatch (exit 9) or a SIGPIPE from
    # head would abort the whole installer here, and the "could not read" skip
    # below could never run.
    free=$(nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits 2>/dev/null | head -1 | tr -d ' ' || true)
    if [[ -z "$free" ]]; then
      reason="could not read free GPU memory"
    elif (( free < AUDIOAGENT_MIN_VRAM_MIB )); then
      reason="only ${free} MiB of GPU memory free, ${AUDIOAGENT_MIN_VRAM_MIB} MiB needed"
    fi
  fi
  # The token is AudioAgent's business, not ours: it reads $HF_TOKEN, and
  # huggingface_hub falls back to the token `huggingface-cli login` cached.
  # Either one counts here; the gate exists only so a machine with no token at
  # all is told before models start downloading.
  if [[ -z "$reason" && -z "${HF_TOKEN:-}" && ! -s "$HF_TOKEN_CACHE" ]]; then
    reason="no Hugging Face token (accept the terms at https://hf.co/pyannote/speaker-diarization-community-1, then export \$HF_TOKEN or run: huggingface-cli login)"
  fi
  # The repository is private for now. Asked last, because it needs the network,
  # and never with a password prompt: a refusal must skip, not stop the install.
  if [[ -z "$reason" && ! -d "$AUDIOAGENT_DIR/.git" ]] \
     && ! GIT_TERMINAL_PROMPT=0 git ls-remote "$AUDIOAGENT_REPO" HEAD >/dev/null 2>&1; then
    reason="no access to $AUDIOAGENT_REPO"
  fi
  if [[ -n "$reason" ]]; then
    say "Skipping AudioAgent: $reason"
    echo "    OverlAI works without it; the microphone button stays hidden."
    return 0
  fi

  say "Installing AudioAgent $AUDIOAGENT_REF into $AUDIOAGENT_DIR"
  if [[ -d "$AUDIOAGENT_DIR/.git" ]]; then
    git -C "$AUDIOAGENT_DIR" fetch --tags --quiet origin
  else
    mkdir -p "$(dirname "$AUDIOAGENT_DIR")"
    git clone --quiet "$AUDIOAGENT_REPO" "$AUDIOAGENT_DIR"
  fi
  # Only when it is not already there: $AUDIOAGENT_DIR may be a checkout
  # someone works in, and detaching their branch onto the same commit buys
  # nothing.
  if [[ "$(git -C "$AUDIOAGENT_DIR" rev-parse HEAD)" \
     != "$(git -C "$AUDIOAGENT_DIR" rev-parse "$AUDIOAGENT_REF^{commit}")" ]]; then
    git -C "$AUDIOAGENT_DIR" checkout --quiet "$AUDIOAGENT_REF"
  fi

  # Written only from an explicit $HF_TOKEN. A cached login token needs no
  # copy, and copying it would give AudioAgent a second, staler source.
  if [[ -n "${HF_TOKEN:-}" && ! -f "$AUDIOAGENT_DIR/.env" ]]; then
    printf 'HF_TOKEN=%s\n' "$HF_TOKEN" > "$AUDIOAGENT_DIR/.env"
    chmod 600 "$AUDIOAGENT_DIR/.env"
  fi

  say "Syncing AudioAgent's dependencies (this downloads models on first run)"
  (cd "$AUDIOAGENT_DIR" && uv sync --quiet)

  say "Installing the AudioAgent systemd user service"
  # Templated to a temporary file first: `> "$UNIT_DIR/..."` truncates the
  # target before python3 runs, so a ref without audioagent.service.in would
  # otherwise leave an empty unit sitting there to be enabled.
  local unit
  unit=$(mktemp)
  if ! REPO="$AUDIOAGENT_DIR" UV="$(command -v uv)" python3 -c '
import os, sys
text = open(sys.argv[1]).read()
text = text.replace("@REPO@", os.environ["REPO"]).replace("@UV@", os.environ["UV"])
sys.stdout.write(text)
' "$AUDIOAGENT_DIR/audioagent.service.in" > "$unit"; then
    rm -f "$unit"
    say "Skipping AudioAgent: $AUDIOAGENT_REF has no audioagent.service.in"
    return 0
  fi
  mv "$unit" "$UNIT_DIR/audioagent.service"
  systemctl --user daemon-reload
  systemctl --user enable --now audioagent.service

  say "AudioAgent is listening in standby on http://localhost:8110"
  echo "    Your microphone is open from login and the last 30s of audio is"
  echo "    held in memory. That is what lets a transcript start before you"
  echo "    asked for one. Stop it with: systemctl --user disable --now audioagent"
}

if [[ "${OVERLAI_WITH_AUDIO:-ask}" == "no" ]]; then
  say "Skipping AudioAgent (OVERLAI_WITH_AUDIO=no)"
elif [[ "${OVERLAI_WITH_AUDIO:-ask}" == "yes" ]]; then
  install_audioagent
elif [[ -t 0 ]]; then
  printf '\n'
  say "Transcripts as Context need AudioAgent, a separate always-on service."
  echo "    It holds your microphone from login and keeps the last 30s of audio"
  echo "    in memory, which is what lets a transcript reach back in time."
  read -r -p "    Install it? [y/N] " answer
  # An if, not `cond && install_audioagent || ...`: a function called from an
  # && / || list runs with errexit suppressed, so a failing git clone or
  # uv sync would carry on and enable a half-written unit.
  if [[ "$answer" =~ ^[Yy] ]]; then
    install_audioagent
  else
    say "Skipping AudioAgent"
  fi
else
  say "Skipping AudioAgent (not a terminal; set OVERLAI_WITH_AUDIO=yes to install)"
fi

# The tray icon and its menu need both a watcher on the session bus and this
# typelib. Without them OverlAI falls back to notifications, which always work.
if ! python3 -c 'import gi; gi.require_version("Dbusmenu", "0.4")' 2>/dev/null; then
  say "No tray support: listening will be announced with notifications instead"
  echo "    For a tray icon with a menu: sudo apt install gir1.2-dbusmenu-glib-0.4"
  echo "    and enable an AppIndicator GNOME Shell extension."
fi

# --- 7. Verify -------------------------------------------------------------
say "Checking the backend"
"$REPO/.venv/bin/overlai" check || true

printf '\n\033[1mDone.\033[0m Press %s to summon the overlay, %s to screenshot into it, %s to listen.\n' \
  "$BINDING" "$CAPTURE_BINDING" "$LISTEN_BINDING"
echo "Logs: journalctl --user -u overlai -f"
