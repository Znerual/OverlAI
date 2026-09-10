"""Appearance: the Scheme, the Glass, and the CSS they produce.

See docs/adr/0008-glass-without-blur.md. GNOME 46 gives ordinary applications
no backdrop blur, so the translucency is spent on the frame while the Panels
stay near-solid, and a light Scheme refuses to go as thin as a dark one.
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
class Appearance:
    scheme: str
    glass: float
    ui_font_size: int
    text_font_size: int


PALETTES = {
    "dark": {
        "frame": "24, 25, 30",
        "panel": "34, 36, 43",
        "text": "#f2f4f8",
        "label": "#cbd3e3",
        "muted": "#98a2b8",
        "accent": "#8ab4ff",
        "border": "rgba(255, 255, 255, 0.10)",
        "error": "#ff8f8f",
    },
    "light": {
        "frame": "250, 250, 252",
        "panel": "255, 255, 255",
        "text": "#15181f",
        "label": "#3a4150",
        "muted": "#5d6675",
        "accent": "#2f5bd7",
        "border": "rgba(0, 0, 0, 0.12)",
        "error": "#b3261e",
    },
}


def scheme_index(scheme: str) -> int:
    """Which settings row a configured Scheme selects.

    Unknown values render fine (they follow the system), so they must not be
    what stops the settings window from opening either.
    """
    return SCHEMES.index(scheme) if scheme in SCHEMES else 0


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


def build_css(appearance: Appearance, *, desktop_prefers_dark: bool) -> str:
    """The whole stylesheet, rebuilt whenever the Appearance changes."""
    scheme = effective_scheme(
        appearance.scheme, desktop_prefers_dark=desktop_prefers_dark
    )
    colour = PALETTES[scheme]
    frame = frame_alpha(appearance.glass, scheme)
    panel = panel_alpha(appearance.glass, scheme)

    return f"""
/* Frame: the translucent part. */
window.overlai {{
  background-color: rgba({colour["frame"]}, {frame});
  color: {colour["text"]};
  border-radius: 14px;
}}
window.overlai headerbar {{
  background-color: transparent;
  background-image: none;
  border: none;
  box-shadow: none;
  min-height: 38px;
  color: {colour["text"]};
}}
window.overlai headerbar windowtitle {{
  font-size: {appearance.ui_font_size}pt;
  font-weight: 600;
  color: {colour["muted"]};
}}

/* Panels: near-solid, because they have to stay readable over anything. */
.overlai-panel {{
  background-color: rgba({colour["panel"]}, {panel});
  border: 1px solid {colour["border"]};
  border-radius: 12px;
  padding: 8px 12px 10px 12px;
}}
.overlai-bar {{
  padding: 4px 10px 4px 12px;
  border-radius: 10px;
}}
.overlai-panel textview,
.overlai-panel textview text {{
  background-color: transparent;
  color: {colour["text"]};
  font-size: {appearance.text_font_size}pt;
}}
.overlai-panel scrolledwindow {{
  background-color: transparent;
}}
.overlai-reply textview,
.overlai-reply textview text {{
  font-family: "Ubuntu Sans Mono", "Cascadia Mono", monospace;
}}
.overlai-input textview,
.overlai-input textview text {{
  font-family: "Ubuntu Sans", sans-serif;
}}

/* Labels: bright, small and spaced. Their being dim is what started this. */
.overlai-label {{
  font-family: "Ubuntu Sans", sans-serif;
  font-size: {max(7, appearance.ui_font_size - 2)}pt;
  font-weight: 700;
  letter-spacing: 1px;
  text-transform: uppercase;
  color: {colour["label"]};
}}
.overlai-hint {{
  font-family: "Ubuntu Sans", sans-serif;
  font-size: {max(7, appearance.ui_font_size - 2)}pt;
  color: {colour["muted"]};
}}
.overlai-status {{
  font-family: "Ubuntu Sans", sans-serif;
  font-size: {appearance.ui_font_size}pt;
  color: {colour["muted"]};
}}
.overlai-status.error {{
  color: {colour["error"]};
}}
.overlai-shot-frame {{
  border: 1px solid {colour["border"]};
  border-radius: 8px;
  background-color: rgba({colour["panel"]}, {panel});
}}
window.overlai button {{
  background-image: none;
  background-color: transparent;
  border: 1px solid transparent;
  border-radius: 8px;
  color: {colour["label"]};
}}
window.overlai button:hover {{
  background-color: {colour["border"]};
}}
window.overlai button.suggested-action {{
  background-color: {colour["accent"]};
  color: rgba({colour["frame"]}, 1.0);
  font-weight: 600;
}}
"""
