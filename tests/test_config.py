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
        font_size=14,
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
