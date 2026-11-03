"""Where the config lives, importable without the rest of the package.

The Client runs on every Hotkey press and needs only this and the socket;
importing config.py for it would drag in httpx and cost ~0.2 s a press.
"""

import os
from pathlib import Path


def default_config_path() -> str:
    """The Preset's location, honouring XDG as install.sh does.

    The installer writes the token to the XDG path; if this disagreed, the
    Daemon would read a different file, find no token, and run on defaults.
    """
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return str(Path(base) / "overlai" / "config.toml")


CONFIG_PATH = default_config_path()
