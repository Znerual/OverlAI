"""The Preset: every request setting, persisted as TOML."""

import os
import sys
import tomllib
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from .audioagent import DEFAULT_ENDPOINT, MAX_PREROLL_SECONDS
from .prompt import DEFAULT_SYSTEM_PROMPT
from .theme import Appearance

API_KEY_ENV = "LM_STUDIO_API_KEY"

_TOML_ESCAPES = {
    "\\": "\\\\",
    '"': '\\"',
    "\b": "\\b",
    "\t": "\\t",
    "\n": "\\n",
    "\f": "\\f",
    "\r": "\\r",
}


def default_config_path() -> str:
    """The Preset's location, honouring XDG as install.sh does.

    The installer writes the token to the XDG path; if this disagreed, the
    Daemon would read a different file, find no token, and run on defaults.
    """
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return str(Path(base) / "overlai" / "config.toml")


CONFIG_PATH = default_config_path()


def _toml_string(value: str) -> str:
    """Render a TOML basic string.

    Not ``json.dumps``: its ASCII escaping emits surrogate pairs for anything
    outside the BMP, which TOML rejects as "not a Unicode scalar value" — one
    emoji in the system prompt would make the whole Preset unreadable.
    """
    out = ['"']
    for char in value:
        if char in _TOML_ESCAPES:
            out.append(_TOML_ESCAPES[char])
        elif char < " " or char == "\x7f":
            out.append(f"\\u{ord(char):04X}")
        else:
            out.append(char)
    out.append('"')
    return "".join(out)


@dataclass
class Config:
    base_url: str = "http://10.103.251.185:11242/v1"
    api_key: str = ""
    model: str = "qwen3.8-27b"
    quant: str = "q6_k_xl"
    temperature: float = 0.3
    max_tokens: int = 2048
    timeout: float = 120.0
    thinking: bool = False
    idle_timeout: float = 1800.0
    # The audio side: where AudioAgent is, and how far back a Listen reaches.
    # Localhost is the only sensible endpoint - AudioAgent can only capture the
    # machine it runs on - but it stays configurable for an unusual port.
    audio_endpoint: str = DEFAULT_ENDPOINT
    preroll_seconds: float = 30.0
    listen_enabled: bool = True
    # Appearance: how the Overlay looks, changing nothing about what is sent.
    scheme: str = "system"
    glass: float = 0.80
    ui_font_size: int = 11
    text_font_size: int = 13
    system_prompt: str = field(default=DEFAULT_SYSTEM_PROMPT)

    def __post_init__(self) -> None:
        self.base_url = self.base_url.rstrip("/")
        self.audio_endpoint = self.audio_endpoint.rstrip("/")
        # AudioAgent's ring buffer is sized to its own maximum; asking for more
        # than it can hold would silently get less, so clamp where the number
        # is edited instead.
        self.preroll_seconds = min(max(self.preroll_seconds, 0.0), MAX_PREROLL_SECONDS)

    @property
    def appearance(self) -> Appearance:
        return Appearance(
            scheme=self.scheme,
            glass=self.glass,
            ui_font_size=self.ui_font_size,
            text_font_size=self.text_font_size,
        )

    @property
    def model_id(self) -> str:
        """The id the server knows this Model/Quant pair by."""
        return f"{self.model}@{self.quant}" if self.quant else self.model


def load_config(path: str = CONFIG_PATH) -> Config:
    """Read the Preset, falling back to defaults for anything absent."""
    try:
        with open(path, "rb") as handle:
            data = tomllib.load(handle)
    except (FileNotFoundError, NotADirectoryError):
        return Config()
    except (OSError, tomllib.TOMLDecodeError) as error:
        # Silence here would leave the Daemon talking to the default backend
        # with no token and no clue why.
        print(f"overlai: ignoring {path}: {error}", file=sys.stderr)
        return Config()

    known = {f.name for f in fields(Config)}
    values = {k: v for k, v in data.items() if k in known}
    # font_size drove every font before the two sliders existed. It becomes
    # the text size, which is the one people reached for the slider to change.
    legacy = data.get("font_size")
    if legacy is not None and "text_font_size" not in values:
        values["text_font_size"] = legacy
    return Config(**values)


def save_config(config: Config, path: str = CONFIG_PATH) -> None:
    """Write the Preset, readable only by its owner: it may hold the token."""
    lines = []
    for key, value in asdict(config).items():
        if isinstance(value, bool):
            rendered = "true" if value else "false"
        elif isinstance(value, (int, float)):
            rendered = repr(value)
        else:
            rendered = _toml_string(value)
        lines.append(f"{key} = {rendered}")

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines) + "\n")
    os.chmod(target, 0o600)


def resolve_api_key(config: Config, environ: dict[str, str] | None = None) -> str:
    """The config file is the source of truth; the environment is a fallback.

    A daemon started by systemd never sees an interactive shell's ``.bashrc``,
    so the file is the reliable place. Honouring the environment too means a
    machine that already exports the token needs no second copy of it.
    """
    if config.api_key:
        return config.api_key
    return (environ if environ is not None else os.environ).get(API_KEY_ENV, "")
