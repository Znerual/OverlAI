"""The Presets and the settings they share, persisted as TOML."""

import os
import sys
import tomllib
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path
from typing import NamedTuple

from .audioagent import DEFAULT_ENDPOINT, MAX_PREROLL_SECONDS
from .prompt import DEFAULT_SYSTEM_PROMPT
from .theme import DEFAULT_GLASS_STYLE, Appearance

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


DEFAULT_PRESET_NAME = "LM Studio"
DEFAULT_TIMEOUT = 120.0


@dataclass
class Preset:
    """One named way of asking: a Backend, its token, a Model, and how to ask."""

    name: str = DEFAULT_PRESET_NAME
    base_url: str = "http://10.103.251.185:11242/v1"
    api_key: str = ""
    model: str = "qwen3.8-27b"
    quant: str = "q6_k_xl"
    temperature: float = 0.3
    max_tokens: int = 2048
    thinking: bool = False
    system_prompt: str = field(default=DEFAULT_SYSTEM_PROMPT)

    def __post_init__(self) -> None:
        self.base_url = self.base_url.rstrip("/")

    @property
    def model_id(self) -> str:
        """The id the server knows this Model/Quant pair by."""
        return f"{self.model}@{self.quant}" if self.quant else self.model


class DeletedPreset(NamedTuple):
    """What an undo needs: the Preset, and where in the list it stood."""

    preset: Preset
    index: int


@dataclass
class Config:
    """Every Preset, which one is selected, and what all of them share."""

    presets: list[Preset] = field(default_factory=lambda: [Preset()])
    selected_preset: str = DEFAULT_PRESET_NAME
    timeout: float = DEFAULT_TIMEOUT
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
    glass_style: str = DEFAULT_GLASS_STYLE
    ui_font_size: int = 11
    text_font_size: int = 13

    def __post_init__(self) -> None:
        self.audio_endpoint = self.audio_endpoint.rstrip("/")
        # AudioAgent's ring buffer is sized to its own maximum; asking for more
        # than it can hold would silently get less, so clamp where the number
        # is edited instead.
        self.preroll_seconds = min(max(self.preroll_seconds, 0.0), MAX_PREROLL_SECONDS)

    @property
    def preset(self) -> Preset:
        """The selected Preset, which every Question goes to."""
        return self._named(self.selected_preset) or self.presets[0]

    def add_preset(self) -> Preset:
        """Copy the selected Preset and select the copy.

        A copy rather than defaults: the system prompt is the setting people
        care most about, and retyping it for every server is a chore.
        """
        added = replace(
            self.preset, name=self._free_name(f"Copy of {self.preset.name}")
        )
        self.presets.append(added)
        self.selected_preset = added.name
        return added

    def rename_preset(self, name: str) -> None:
        """Rename the selected Preset, refusing a name it cannot be told apart by."""
        name = name.strip()
        if not name:
            raise ValueError("A Preset needs a name.")
        current = self.preset
        if name != current.name and self._named(name):
            raise ValueError(f"Another Preset is already called '{name}'.")
        current.name = name
        self.selected_preset = name

    def delete_preset(self) -> DeletedPreset:
        """Delete the selected Preset; there must always be one to ask."""
        if len(self.presets) == 1:
            raise ValueError("The last Preset cannot be deleted.")
        index = self.presets.index(self.preset)
        deleted = DeletedPreset(self.presets.pop(index), index)
        self.selected_preset = self.presets[max(index - 1, 0)].name
        return deleted

    def restore_preset(self, deleted: DeletedPreset) -> None:
        """Undo a deletion: back where it was, selected, under a free name."""
        preset = replace(deleted.preset, name=self._free_name(deleted.preset.name))
        self.presets.insert(min(deleted.index, len(self.presets)), preset)
        self.selected_preset = preset.name

    def select_preset(self, name: str) -> None:
        if not self._named(name):
            raise KeyError(name)
        self.selected_preset = name

    def _free_name(self, base: str) -> str:
        name, n = base, 1
        while self._named(name):
            n += 1
            name = f"{base} ({n})"
        return name

    def _named(self, name: str) -> Preset | None:
        return next((preset for preset in self.presets if preset.name == name), None)

    @property
    def appearance(self) -> Appearance:
        return Appearance(
            scheme=self.scheme,
            glass=self.glass,
            glass_style=self.glass_style,
            ui_font_size=self.ui_font_size,
            text_font_size=self.text_font_size,
        )


def load_config(
    path: str = CONFIG_PATH, environ: Mapping[str, str] | None = None
) -> Config:
    """Read the Presets, falling back to defaults for anything absent.

    ``environ`` is consulted only to migrate a file from before Presets.
    """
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

    values = _known(Config, data)
    values.pop("presets", None)
    tables = [entry for entry in data.get("preset") or [] if isinstance(entry, dict)]
    migrated = not tables
    if migrated:
        values["presets"] = [_migrate(data, os.environ if environ is None else environ)]
    else:
        values["presets"] = _distinct([Preset(**_known(Preset, t)) for t in tables])
    # font_size drove every font before the two sliders existed. It becomes
    # the text size, which is the one people reached for the slider to change.
    legacy = data.get("font_size")
    if legacy is not None and "text_font_size" not in values:
        values["text_font_size"] = legacy
    config = Config(**values)
    if migrated:
        # Written back at once, so the exported token is read this one time
        # rather than on every start until some unrelated edit saves the file.
        try:
            save_config(config, path)
        except OSError as error:
            print(f"overlai: could not migrate {path}: {error}", file=sys.stderr)
    return config


def _distinct(presets: list[Preset]) -> list[Preset]:
    """Give a hand-edited file's repeated names a suffix.

    The dropdown selects by name, so a second Preset sharing the first one's
    name could never be selected at all.
    """
    seen: set[str] = set()
    for preset in presets:
        base, n = preset.name, 1
        while preset.name in seen:
            n += 1
            preset.name = f"{base} ({n})"
        seen.add(preset.name)
    return presets


def _migrate(data: dict, environ: Mapping[str, str]) -> Preset:
    """A file from before Presets held one Preset's worth of keys at the top.

    It also may have relied on the exported token, which is no longer read at
    runtime because it would reach whichever Backend a Preset names. It is
    copied here, once, into the Preset it was always meant for.
    """
    preset = Preset(**_known(Preset, data))
    preset.name = DEFAULT_PRESET_NAME
    if not preset.api_key:
        preset.api_key = environ.get(API_KEY_ENV, "")
    return preset


def _known(cls, data: dict) -> dict:
    names = {f.name for f in fields(cls)}
    return {k: v for k, v in data.items() if k in names}


def _toml_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    return _toml_string(value)


def save_config(config: Config, path: str = CONFIG_PATH) -> None:
    """Write the Presets, readable only by their owner: they hold the tokens."""
    shared = asdict(config)
    presets = shared.pop("presets")
    # TOML puts every top-level key before the first table.
    lines = [f"{key} = {_toml_value(value)}" for key, value in shared.items()]
    for preset in presets:
        lines.append("")
        lines.append("[[preset]]")
        lines.extend(f"{key} = {_toml_value(value)}" for key, value in preset.items())

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines) + "\n")
    os.chmod(target, 0o600)
