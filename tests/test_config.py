import pytest

from overlai.config import Config, Preset, load_config, save_config


def test_the_default_is_one_lm_studio_preset_that_is_selected():
    config = Config()
    assert [preset.name for preset in config.presets] == ["LM Studio"]
    preset = config.preset
    assert preset.name == "LM Studio"
    assert preset.base_url == "http://10.103.251.185:11242/v1"
    assert preset.model == "qwen3.8-27b"
    assert preset.quant == "q6_k_xl"
    assert preset.temperature == pytest.approx(0.3)
    assert preset.max_tokens == 2048
    assert preset.thinking is False
    assert config.idle_timeout == 1800


def test_model_id_joins_model_and_quant():
    assert Preset(model="qwen3.8-27b", quant="q6_k_xl").model_id == (
        "qwen3.8-27b@q6_k_xl"
    )


def test_model_id_omits_an_absent_quant():
    assert Preset(model="gemma-4-31b-it", quant="").model_id == "gemma-4-31b-it"


def test_a_trailing_slash_on_the_base_url_is_normalised_away():
    assert Preset(base_url="http://host:1/v1/").base_url == "http://host:1/v1"


def test_a_missing_config_file_yields_defaults():
    assert load_config("/nonexistent/overlai/config.toml") == Config()


def test_a_saved_config_round_trips(tmp_path):
    path = tmp_path / "config.toml"
    original = Config(
        presets=[
            Preset(
                name="Gemma",
                base_url="http://other:1234/v1",
                model="gemma-4-31b-it",
                quant="",
                temperature=0.9,
                max_tokens=100,
                thinking=True,
                api_key="secret",
                system_prompt='he said "hi"\nthen left',
            ),
            Preset(name="LM Studio", api_key="another"),
        ],
        selected_preset="LM Studio",
        ui_font_size=14,
        text_font_size=15,
    )
    save_config(original, str(path))
    assert load_config(str(path)) == original


def test_a_saved_config_is_not_world_readable(tmp_path):
    path = tmp_path / "config.toml"
    save_config(Config(presets=[Preset(api_key="secret")]), str(path))
    assert path.stat().st_mode & 0o077 == 0


def test_unknown_keys_in_the_file_are_ignored(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        'nonsense = 1\n\n[[preset]]\nname = "A"\nmodel = "gemma-4-31b-it"\n'
        "nonsense = 2\n"
    )
    assert load_config(str(path)).preset.model == "gemma-4-31b-it"


def test_a_config_from_before_presets_becomes_one_lm_studio_preset(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        'base_url = "http://old:1/v1"\napi_key = "tok"\nmodel = "gemma"\n'
        'quant = ""\ntemperature = 0.7\nmax_tokens = 512\nthinking = true\n'
        'system_prompt = "Be brief."\nscheme = "dark"\n'
    )
    config = load_config(str(path), environ={})
    assert config.presets == [
        Preset(
            name="LM Studio",
            base_url="http://old:1/v1",
            api_key="tok",
            model="gemma",
            quant="",
            temperature=0.7,
            max_tokens=512,
            thinking=True,
            system_prompt="Be brief.",
        )
    ]
    assert config.preset.name == "LM Studio"
    assert config.scheme == "dark"


def test_migration_takes_the_exported_token_once_when_the_file_had_none(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('model = "gemma"\n')
    config = load_config(str(path), environ={"LM_STUDIO_API_KEY": "env"})
    assert config.preset.api_key == "env"


def test_migration_keeps_a_token_the_file_already_had(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('api_key = "from-file"\n')
    config = load_config(str(path), environ={"LM_STUDIO_API_KEY": "env"})
    assert config.preset.api_key == "from-file"


def test_a_preset_without_a_token_never_borrows_the_exported_one(tmp_path):
    # The exported token belongs to one Backend; lending it to every Preset
    # with an empty field would send it to whichever Backend that names.
    path = tmp_path / "config.toml"
    path.write_text('[[preset]]\nname = "Elsewhere"\nbase_url = "http://x/v1"\n')
    config = load_config(str(path), environ={"LM_STUDIO_API_KEY": "env"})
    assert config.preset.api_key == ""


def test_a_selected_name_that_no_preset_has_falls_back_to_the_first(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        'selected_preset = "Gone"\n\n[[preset]]\nname = "A"\n\n[[preset]]\nname = "B"\n'
    )
    assert load_config(str(path)).preset.name == "A"


def test_non_ascii_survives_the_round_trip(tmp_path):
    # json.dumps would emit 🙂 here, which TOML rejects outright,
    # and a rejected file silently reverts every setting to its default.
    path = tmp_path / "config.toml"
    original = Config(
        presets=[Preset(system_prompt="Be concise 🙂 — always", api_key="tok123")]
    )
    save_config(original, str(path))
    assert load_config(str(path)) == original


def test_quotes_backslashes_and_control_characters_survive(tmp_path):
    path = tmp_path / "config.toml"
    original = Config(
        presets=[Preset(api_key='a"b\\c', system_prompt="tab\there\x7fdel")]
    )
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


# ---------- managing Presets ----------


def test_a_new_preset_copies_the_selected_one_and_becomes_selected():
    config = Config(presets=[Preset(name="Qwen", system_prompt="Mine.", api_key="t")])
    added = config.add_preset()
    assert added.name == "Copy of Qwen"
    assert (added.system_prompt, added.api_key) == ("Mine.", "t")
    assert config.preset is added
    assert [preset.name for preset in config.presets] == ["Qwen", "Copy of Qwen"]


def test_copying_twice_still_gives_every_preset_its_own_name():
    config = Config(presets=[Preset(name="Qwen")])
    config.add_preset()
    config.select_preset("Qwen")
    assert config.add_preset().name == "Copy of Qwen (2)"


def test_renaming_the_selected_preset_keeps_it_selected():
    config = Config(presets=[Preset(name="LM Studio")])
    config.rename_preset("Workstation")
    assert config.preset.name == "Workstation"
    assert config.selected_preset == "Workstation"


def test_a_name_another_preset_has_is_refused():
    # The dropdown is the only way to tell Presets apart, and the selection
    # is stored by name.
    config = Config(presets=[Preset(name="A"), Preset(name="B")], selected_preset="B")
    with pytest.raises(ValueError, match="already"):
        config.rename_preset("A")
    assert [preset.name for preset in config.presets] == ["A", "B"]


def test_a_blank_name_is_refused():
    config = Config()
    with pytest.raises(ValueError):
        config.rename_preset("   ")
    assert config.preset.name == "LM Studio"


def test_deleting_the_selected_preset_selects_its_neighbour():
    config = Config(
        presets=[Preset(name="A"), Preset(name="B"), Preset(name="C")],
        selected_preset="B",
    )
    config.delete_preset()
    assert [preset.name for preset in config.presets] == ["A", "C"]
    assert config.preset.name == "A"


def test_the_last_preset_cannot_be_deleted():
    config = Config()
    with pytest.raises(ValueError):
        config.delete_preset()
    assert len(config.presets) == 1


def test_a_migrated_config_is_written_back_so_the_token_is_read_only_once(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('model = "gemma"\n')
    load_config(str(path), environ={"LM_STUDIO_API_KEY": "env"})
    config = load_config(str(path), environ={})
    assert config.preset.api_key == "env"
    assert config.preset.model == "gemma"
    assert path.stat().st_mode & 0o077 == 0


def test_a_hand_edited_file_with_repeated_names_keeps_every_preset_reachable(
    tmp_path,
):
    path = tmp_path / "config.toml"
    path.write_text(
        '[[preset]]\nname = "A"\nmodel = "one"\n\n'
        '[[preset]]\nname = "A"\nmodel = "two"\n\n'
        '[[preset]]\nmodel = "three"\n'
    )
    config = load_config(str(path))
    assert [preset.name for preset in config.presets] == ["A", "A (2)", "LM Studio"]
    config.select_preset("A (2)")
    assert config.preset.model == "two"


def test_a_deleted_preset_comes_back_where_it_was_and_selected():
    config = Config(
        presets=[Preset(name="A"), Preset(name="B", api_key="t"), Preset(name="C")],
        selected_preset="B",
    )
    deleted = config.delete_preset()
    config.restore_preset(deleted)
    assert [preset.name for preset in config.presets] == ["A", "B", "C"]
    assert config.preset.name == "B"
    assert config.preset.api_key == "t"


def test_a_restored_preset_whose_name_was_taken_meanwhile_gets_a_free_one():
    config = Config(presets=[Preset(name="A"), Preset(name="B")], selected_preset="B")
    deleted = config.delete_preset()
    config.add_preset()
    config.rename_preset("B")
    config.restore_preset(deleted)
    assert [preset.name for preset in config.presets] == ["A", "B (2)", "B"]
    assert config.preset.name == "B (2)"
