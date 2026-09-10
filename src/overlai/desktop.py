"""What the desktop itself says: colour scheme and font sizes."""

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio

from .theme import TEXT_FONT_RANGE, UI_FONT_RANGE

INTERFACE_SCHEMA = "org.gnome.desktop.interface"
COLOR_SCHEME_KEY = "color-scheme"


def clamp_font_sizes(ui: int, text: int) -> tuple[int, int]:
    """Hold desktop sizes to what the sliders accept."""
    return (
        min(UI_FONT_RANGE[1], max(UI_FONT_RANGE[0], ui)),
        min(TEXT_FONT_RANGE[1], max(TEXT_FONT_RANGE[0], text)),
    )


def parse_font_size(description: str, fallback: int) -> int:
    """The point size out of a Pango font description like 'Ubuntu Sans 11'.

    The family may itself contain digits ('Cascadia Mono PL 12'), so only a
    trailing number counts, and a description without one keeps the fallback.
    """
    tail = description.strip().rsplit(" ", 1)[-1] if description.strip() else ""
    try:
        size = float(tail)
    except ValueError:
        return fallback
    return int(size) if 1 <= size <= 96 else fallback


def _interface_settings() -> Gio.Settings | None:
    """The desktop's interface settings, or None if they are unusable here.

    The schema existing is not enough: color-scheme arrived in GNOME 42, and
    reading a missing key is fatal in GLib rather than an error we could catch.
    """
    source = Gio.SettingsSchemaSource.get_default()
    if source is None:
        return None
    schema = source.lookup(INTERFACE_SCHEMA, True)
    if schema is None or not schema.has_key(COLOR_SCHEME_KEY):
        return None
    return Gio.Settings.new(INTERFACE_SCHEMA)


def desktop_prefers_dark() -> bool:
    """Whether the desktop asks for dark. 'default' means light."""
    settings = _interface_settings()
    if settings is None:
        return False
    return settings.get_string(COLOR_SCHEME_KEY) == "prefer-dark"


def desktop_font_sizes(ui_fallback: int, text_fallback: int) -> tuple[int, int]:
    """The desktop's own interface and monospace sizes.

    Used to seed the Appearance on first run, so the Overlay arrives looking
    like it belongs here and the sliders are an override rather than a fix.
    """
    settings = _interface_settings()
    if settings is None:
        return clamp_font_sizes(ui_fallback, text_fallback)
    return clamp_font_sizes(
        parse_font_size(settings.get_string("font-name"), ui_fallback),
        parse_font_size(settings.get_string("monospace-font-name"), text_fallback),
    )


def watch_color_scheme(on_change: Callable[[bool], None]) -> Gio.Settings | None:
    """Call ``on_change`` whenever the desktop switches dark and light.

    The Daemon is resident for days, so a Scheme of "system" that only noticed
    the desktop at startup would sit light for a week after you went dark.
    Returns the Settings object, which the caller must keep alive.
    """
    settings = _interface_settings()
    if settings is None:
        return None
    settings.connect(
        f"changed::{COLOR_SCHEME_KEY}",
        lambda s, _key: on_change(s.get_string(COLOR_SCHEME_KEY) == "prefer-dark"),
    )
    return settings
