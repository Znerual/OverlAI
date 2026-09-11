import pytest

from overlai.config import Config, load_config, resolve_api_key, save_config


def test_defaults_point_at_the_configured_backend():
    config = Config()
    assert config.base_url == "http://10.103.251.185:11242/v1"
    assert config.model == "qwen3.8-27b"
    assert config.quant == "q6_k_xl"
    assert config.temperature == pytest.approx(0.3)
    assert config.max_tokens == 2048
    assert config.thinking is False
    assert config.idle_timeout == 1800


def test_model_id_joins_model_and_quant():
    assert Config(model="qwen3.8-27b", quant="q6_k_xl").model_id == (
        "qwen3.8-27b@q6_k_xl"
    )


def test_model_id_omits_an_absent_quant():
    assert Config(model="gemma-4-31b-it", quant="").model_id == "gemma-4-31b-it"


def test_a_trailing_slash_on_the_base_url_is_normalised_away():
    assert Config(base_url="http://host:1/v1/").base_url == "http://host:1/v1"


def test_a_missing_config_file_yields_defaults():
    assert load_config("/nonexistent/overlai/config.toml") == Config()


def test_a_saved_config_round_trips(tmp_path):
    path = tmp_path / "config.toml"
    original = Config(
        model="gemma-4-31b-it",
        quant="",
        temperature=0.9,
        max_tokens=100,
        thinking=True,
        ui_font_size=14,
        text_font_size=15,
        api_key="secret",
        system_prompt='he said "hi"\nthen left',
    )
    save_config(original, str(path))
    assert load_config(str(path)) == original


def test_a_saved_config_is_not_world_readable(tmp_path):
    path = tmp_path / "config.toml"
    save_config(Config(api_key="secret"), str(path))
    assert path.stat().st_mode & 0o077 == 0


def test_unknown_keys_in_the_file_are_ignored(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('model = "gemma-4-31b-it"\nnonsense = 1\n')
    assert load_config(str(path)).model == "gemma-4-31b-it"


def test_the_config_file_wins_over_the_environment():
    resolved = resolve_api_key(
        Config(api_key="from-file"), {"LM_STUDIO_API_KEY": "env"}
    )
    assert resolved == "from-file"


def test_the_environment_is_the_fallback_when_the_file_has_no_key():
    assert resolve_api_key(Config(api_key=""), {"LM_STUDIO_API_KEY": "env"}) == "env"


def test_no_key_anywhere_resolves_to_empty():
    assert resolve_api_key(Config(api_key=""), {}) == ""


def test_non_ascii_survives_the_round_trip(tmp_path):
    # json.dumps would emit 🙂 here, which TOML rejects outright,
    # and a rejected file silently reverts every setting to its default.
    path = tmp_path / "config.toml"
    original = Config(system_prompt="Be concise 🙂 — always", api_key="tok123")
    save_config(original, str(path))
    assert load_config(str(path)) == original


def test_quotes_backslashes_and_control_characters_survive(tmp_path):
    path = tmp_path / "config.toml"
    original = Config(api_key='a"b\\c', system_prompt="tab\there\x7fdel")
    save_config(original, str(path))
    assert load_config(str(path)) == original


def test_an_unparseable_config_reports_the_failure(tmp_path, capsys):
    path = tmp_path / "config.toml"
    path.write_text("this is not = = toml\n")
    assert load_config(str(path)) == Config()
    assert "config.toml" in capsys.readouterr().err


def test_the_config_path_honours_xdg_config_home(monkeypatch):
    from overlai.config import default_config_path

    monkeypatch.setenv("XDG_CONFIG_HOME", "/xdg")
    assert default_config_path() == "/xdg/overlai/config.toml"
    monkeypatch.delenv("XDG_CONFIG_HOME")
    assert default_config_path().endswith("/.config/overlai/config.toml")


def test_appearance_defaults_are_glass_following_the_system():
    config = Config()
    assert config.scheme == "system"
    assert config.glass == pytest.approx(0.80)
    assert config.ui_font_size == 11
    assert config.text_font_size == 13


def test_the_appearance_view_carries_the_looks_and_nothing_else():
    config = Config(scheme="dark", glass=0.6, ui_font_size=10, text_font_size=18)
    appearance = config.appearance
    assert (appearance.scheme, appearance.glass) == ("dark", 0.6)
    assert (appearance.ui_font_size, appearance.text_font_size) == (10, 18)


def test_a_config_written_before_the_two_sliders_keeps_its_font_size(tmp_path):
    # font_size drove every font; it becomes the text size, which is the one
    # people actually reached for the slider to change.
    path = tmp_path / "config.toml"
    path.write_text('model = "m"\nfont_size = 17\n')
    config = load_config(str(path))
    assert config.text_font_size == 17
    assert config.ui_font_size == 11


def test_an_explicit_text_font_size_wins_over_a_legacy_font_size(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("font_size = 17\ntext_font_size = 20\n")
    assert load_config(str(path)).text_font_size == 20


def test_appearance_settings_round_trip(tmp_path):
    path = tmp_path / "config.toml"
    original = Config(scheme="light", glass=0.55, ui_font_size=14, text_font_size=9)
    save_config(original, str(path))
    assert load_config(str(path)) == original


# ---------- the audio side ----------


def test_the_audio_defaults_point_at_a_local_audioagent():
    config = Config()
    assert config.audio_endpoint == "http://localhost:8110"
    assert config.preroll_seconds == 30.0
    assert config.listen_enabled is True


def test_the_audio_settings_survive_a_round_trip(tmp_path):
    path = str(tmp_path / "config.toml")
    save_config(
        Config(audio_endpoint="http://localhost:9999/", preroll_seconds=120.0),
        path,
    )

    config = load_config(path)
    assert config.audio_endpoint == "http://localhost:9999"
    assert config.preroll_seconds == 120.0


def test_an_absurd_preroll_is_clamped_rather_than_sent():
    assert Config(preroll_seconds=9999.0).preroll_seconds == 300.0
    assert Config(preroll_seconds=-5.0).preroll_seconds == 0.0
