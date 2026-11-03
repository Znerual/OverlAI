"""Appearance: the Scheme, the Glass, and how the Overlay is drawn from them.

See docs/adr/0008-glass-without-blur.md. GNOME 46 gives ordinary applications
no backdrop blur, so whatever shows through the window arrives sharp. The
frame is where translucency is spent; the Panels holding text stay more
opaque, and a light Scheme refuses to go as thin as a dark one.

This module is pure: it decides colours, looks and materials as plain values,
and ui.py hands them to Raven. That keeps it testable without a display.
"""

from dataclasses import dataclass

SCHEMES = ("system", "dark", "light")
# Below this a light Scheme stops being a panel and becomes a haze.
LIGHT_MIN_GLASS = 0.75
# Panels sit this much more opaque than the frame, so text never ends up
# stranded on a see-through background.
PANEL_OFFSET = 0.12
MIN_GLASS = 0.5
MAX_GLASS = 1.0
# What the two size sliders accept. Anything seeded from the desktop is
# clamped to these, or the row would clamp it and write the smaller value back.
UI_FONT_RANGE = (9, 16)
TEXT_FONT_RANGE = (9, 24)


@dataclass(frozen=True)
class GlassStyle:
    """One way of drawing the Overlay, picked by name in settings.

    ``look`` names a Raven look family, completed with _DARK or _LIGHT.
    ``material`` is what the Panels are made of. ``own_backdrop`` draws
    Raven's soft wallpaper behind the Panels instead of the desktop, giving
    the glass something to refract at the cost of the window being opaque.
    """

    label: str
    look: str
    material: str
    own_backdrop: bool = False


# In the order settings offers them. Frosted won a side-by-side trial over a
# real desktop (ADR-0012); the others stay for taste and for other wallpapers.
GLASS_STYLES: dict[str, GlassStyle] = {
    "frosted": GlassStyle("Frosted glass", "RAVEN_GLASS", "FROSTED_GLASS"),
    "clear": GlassStyle("Clear glass", "RAVEN_GLASS", "GLASS"),
    "tinted": GlassStyle("Tinted glass", "RAVEN_GLASS", "TINTED_GLASS"),
    "liquid": GlassStyle("Liquid glass", "MACOS_GLASS", "FROSTED_GLASS"),
    "backdrop": GlassStyle(
        "Frosted over its own backdrop", "RAVEN_GLASS", "FROSTED_GLASS", True
    ),
    "solid": GlassStyle("Solid panels", "GNOME", "SOLID"),
}
DEFAULT_GLASS_STYLE = "frosted"


@dataclass(frozen=True)
class Appearance:
    scheme: str
    glass: float
    ui_font_size: int
    text_font_size: int
    glass_style: str = DEFAULT_GLASS_STYLE


PALETTES = {
    "dark": {
        "frame": "#18191e",
        "panel": "#22242b",
        "text": "#f2f4f8",
        "label": "#cbd3e3",
        "muted": "#98a2b8",
        "accent": "#8ab4ff",
        # Text on an accent fill: the light blue needs dark letters.
        "on_accent": "#0b1a33",
        "error": "#ff8f8f",
    },
    "light": {
        "frame": "#fafafc",
        "panel": "#ffffff",
        "text": "#15181f",
        "label": "#3a4150",
        "muted": "#5d6675",
        "accent": "#2f5bd7",
        "on_accent": "#ffffff",
        "error": "#b3261e",
    },
}


@dataclass(frozen=True)
class Rendering:
    """Everything ui.py needs to draw one Appearance."""

    scheme: str
    look: str
    material: str
    own_backdrop: bool
    frame_alpha: float
    panel_alpha: float
    colours: dict[str, str]
    ui_font_size: int
    text_font_size: int


def scheme_index(scheme: str) -> int:
    """Which settings row a configured Scheme selects.

    Unknown values render fine (they follow the system), so they must not be
    what stops the settings window from opening either.
    """
    return SCHEMES.index(scheme) if scheme in SCHEMES else 0


def glass_style_index(name: str) -> int:
    names = list(GLASS_STYLES)
    return names.index(name) if name in names else names.index(DEFAULT_GLASS_STYLE)


def effective_scheme(scheme: str, *, desktop_prefers_dark: bool) -> str:
    """Resolve a configured Scheme to the one actually rendered."""
    if scheme in ("dark", "light"):
        return scheme
    return "dark" if desktop_prefers_dark else "light"


def frame_alpha(glass: float, scheme: str) -> float:
    """How see-through the window frame is."""
    glass = min(MAX_GLASS, max(MIN_GLASS, glass))
    if scheme == "light":
        return max(glass, LIGHT_MIN_GLASS)
    return glass


def panel_alpha(glass: float, scheme: str) -> float:
    """How see-through a Panel is: always less than the frame around it."""
    return min(1.0, frame_alpha(glass, scheme) + PANEL_OFFSET)


def render(appearance: Appearance, *, desktop_prefers_dark: bool) -> Rendering:
    """Resolve an Appearance against the desktop into concrete values."""
    scheme = effective_scheme(
        appearance.scheme, desktop_prefers_dark=desktop_prefers_dark
    )
    style = (
        GLASS_STYLES.get(appearance.glass_style) or GLASS_STYLES[DEFAULT_GLASS_STYLE]
    )
    return Rendering(
        scheme=scheme,
        look=f"{style.look}_{scheme.upper()}",
        material=style.material,
        own_backdrop=style.own_backdrop,
        frame_alpha=frame_alpha(appearance.glass, scheme),
        panel_alpha=panel_alpha(appearance.glass, scheme),
        colours=PALETTES[scheme],
        ui_font_size=appearance.ui_font_size,
        text_font_size=appearance.text_font_size,
    )
