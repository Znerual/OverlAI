from overlai.desktop import parse_font_size


def test_a_plain_description_yields_its_size():
    assert parse_font_size("Ubuntu Sans 11", 13) == 11


def test_a_family_containing_digits_does_not_confuse_it():
    assert parse_font_size("Cascadia Mono PL 12", 13) == 12


def test_a_description_without_a_size_keeps_the_fallback():
    assert parse_font_size("Ubuntu Sans", 13) == 13
    assert parse_font_size("", 13) == 13


def test_a_fractional_size_is_truncated():
    assert parse_font_size("Noto Sans 10.5", 13) == 10


def test_an_absurd_size_is_refused():
    assert parse_font_size("Ubuntu Sans 0", 13) == 13
    assert parse_font_size("Ubuntu Sans 400", 13) == 13


def test_a_desktop_size_outside_the_slider_range_is_clamped():
    # An accessibility desktop at 20pt would otherwise be written to config,
    # clamped by the spin row, and written back smaller on the next change.
    from overlai.desktop import clamp_font_sizes

    assert clamp_font_sizes(20, 30) == (16, 24)
    assert clamp_font_sizes(4, 4) == (9, 9)


def test_a_size_inside_the_range_is_left_alone():
    from overlai.desktop import clamp_font_sizes

    assert clamp_font_sizes(11, 13) == (11, 13)
