import pytest

from overlai.theme import (
    GLASS_STYLES,
    LIGHT_MIN_GLASS,
    PANEL_OFFSET,
    Appearance,
    effective_scheme,
    frame_alpha,
    panel_alpha,
    render,
)


def appearance(**kwargs) -> Appearance:
    defaults = {
        "scheme": "system",
        "glass": 0.80,
        "ui_font_size": 11,
        "text_font_size": 13,
    }
    return Appearance(**{**defaults, **kwargs})


def test_an_explicit_scheme_ignores_the_desktop():
    assert effective_scheme("dark", desktop_prefers_dark=False) == "dark"
    assert effective_scheme("light", desktop_prefers_dark=True) == "light"


def test_following_the_system_takes_the_desktop_setting():
    assert effective_scheme("system", desktop_prefers_dark=True) == "dark"
    assert effective_scheme("system", desktop_prefers_dark=False) == "light"


def test_an_unknown_scheme_falls_back_to_following_the_system():
    assert effective_scheme("chartreuse", desktop_prefers_dark=True) == "dark"


def test_dark_glass_may_go_as_thin_as_the_slider_allows():
    assert frame_alpha(0.5, "dark") == pytest.approx(0.5)


def test_light_glass_clamps_because_it_has_no_edges_over_a_white_page():
    assert frame_alpha(0.5, "light") == pytest.approx(LIGHT_MIN_GLASS)
    assert frame_alpha(0.9, "light") == pytest.approx(0.9)


def test_panels_are_always_more_opaque_than_the_frame():
    for glass in (0.5, 0.65, 0.8, 0.95):
        for scheme in ("dark", "light"):
            assert panel_alpha(glass, scheme) > frame_alpha(glass, scheme)


def test_panels_never_exceed_fully_opaque():
    assert panel_alpha(1.0, "dark") == pytest.approx(1.0)
    assert panel_alpha(0.97, "dark") <= 1.0


def test_a_fully_opaque_setting_turns_the_glass_off_entirely():
    # 1.0 is the escape hatch: an ordinary window, for screen-sharing.
    assert frame_alpha(1.0, "dark") == pytest.approx(1.0)
    assert frame_alpha(1.0, "light") == pytest.approx(1.0)


def test_the_rendering_carries_both_font_sizes():
    look = render(
        appearance(ui_font_size=9, text_font_size=22), desktop_prefers_dark=True
    )
    assert look.ui_font_size == 9
    assert look.text_font_size == 22


def test_the_rendering_carries_the_glass_alphas():
    look = render(appearance(glass=0.6, scheme="dark"), desktop_prefers_dark=True)
    assert look.frame_alpha == pytest.approx(0.6)
    assert look.panel_alpha == pytest.approx(0.6 + PANEL_OFFSET)


def test_dark_and_light_produce_different_colours():
    dark = render(appearance(scheme="dark"), desktop_prefers_dark=False)
    light = render(appearance(scheme="light"), desktop_prefers_dark=False)
    assert dark.colours != light.colours
    assert dark.look.endswith("_DARK")
    assert light.look.endswith("_LIGHT")


def test_an_unknown_glass_style_falls_back_rather_than_raising():
    # A hand-edited config must not be what stops the Overlay from drawing.
    look = render(appearance(glass_style="stained"), desktop_prefers_dark=True)
    default = render(appearance(), desktop_prefers_dark=True)
    assert look.material == default.material


def test_every_glass_style_names_a_look_and_material_raven_has():
    from overlai.rv import r

    for name in GLASS_STYLES:
        for scheme in ("dark", "light"):
            look = render(
                appearance(glass_style=name, scheme=scheme), desktop_prefers_dark=True
            )
            assert hasattr(r, f"R_LOOK_{look.look}"), (name, look.look)
            assert hasattr(r, f"R_MATERIAL_{look.material}"), (name, look.material)


def test_a_known_scheme_maps_to_its_row():
    from overlai.theme import SCHEMES, scheme_index

    assert scheme_index("system") == SCHEMES.index("system")
    assert scheme_index("dark") == SCHEMES.index("dark")
    assert scheme_index("light") == SCHEMES.index("light")


def test_an_unknown_scheme_maps_to_the_first_row_rather_than_raising():
    # A hand-edited scheme = "auto" renders fine, so it must not be the thing
    # that stops the settings window from opening.
    from overlai.theme import scheme_index

    assert scheme_index("auto") == 0
    assert scheme_index("") == 0
