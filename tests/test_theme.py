import pytest

from overlai.theme import (
    LIGHT_MIN_GLASS,
    Appearance,
    build_css,
    effective_scheme,
    frame_alpha,
    panel_alpha,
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


def test_the_css_carries_both_font_sizes():
    css = build_css(
        appearance(ui_font_size=9, text_font_size=22), desktop_prefers_dark=True
    )
    assert "9pt" in css
    assert "22pt" in css


def test_the_css_paints_a_translucent_window_background():
    css = build_css(appearance(glass=0.6, scheme="dark"), desktop_prefers_dark=True)
    assert "0.6" in css
    assert "rgba(" in css


def test_dark_and_light_produce_different_colours():
    dark = build_css(appearance(scheme="dark"), desktop_prefers_dark=False)
    light = build_css(appearance(scheme="light"), desktop_prefers_dark=False)
    assert dark != light


def test_labels_are_not_dimmed():
    # The complaint that started this: labels carried GTK's dim-label class.
    css = build_css(appearance(), desktop_prefers_dark=True)
    assert "dim-label" not in css


def test_the_css_is_valid_gtk_css():
    gi = pytest.importorskip("gi")
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    if not Gtk.init_check():
        pytest.skip("no display available")

    for scheme in ("dark", "light"):
        for glass in (0.5, 0.8, 1.0):
            provider = Gtk.CssProvider()
            errors: list[str] = []
            provider.connect(
                "parsing-error",
                lambda _p, _s, error, sink=errors: sink.append(error.message),
            )
            provider.load_from_string(
                build_css(
                    appearance(scheme=scheme, glass=glass), desktop_prefers_dark=True
                )
            )
            assert not errors, f"{scheme} @ {glass}: {errors}"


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
