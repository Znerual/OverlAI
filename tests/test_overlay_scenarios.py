"""Scenario tests for the Overlay's turn bookkeeping.

The GTK layer is deliberately thin, but these particular behaviours are ones a
review found broken by inspection and they are cheap to pin down. They need a
display, so they skip where there isn't one.
"""

import threading
import time

import pytest

gi = pytest.importorskip("gi")
gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk

if not Gtk.init_check():
    pytest.skip("no display available", allow_module_level=True)

from test_shot import png_bytes

from overlai import ui
from overlai.audioagent import AudioAgentDown, AudioAgentStatus, Listening
from overlai.models import ModelInfo
from overlai.shot import Shot
from overlai.transcript import Transcript
from overlai.ui import Overlay

VISION = {"seeing": ModelInfo("seeing", [], True, frozenset({""}))}
TEXT_ONLY = {"blind": ModelInfo("blind", [], False, frozenset({""}))}


@pytest.fixture
def overlay(tmp_path):
    app = Gtk.Application(
        application_id="dev.overlai.Tests", flags=Gio.ApplicationFlags.NON_UNIQUE
    )
    window = Overlay(app, str(tmp_path / "config.toml"))
    yield window
    window.destroy()


def wait_for(condition, *, seconds: float = 2.0) -> None:
    context = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        context.iteration(False)
        time.sleep(0.005)
    assert condition()


def a_shot() -> Shot:
    return Shot.from_png(png_bytes(40, 30))


def test_a_shot_is_attached_and_discarded(overlay):
    overlay.set_shot(a_shot())
    assert overlay.shot is not None
    assert overlay.shot_strip.get_visible()

    overlay.set_shot(None)
    assert overlay.shot is None
    assert not overlay.shot_strip.get_visible()


def test_a_text_only_model_refuses_a_shot(overlay):
    overlay.set_catalog(TEXT_ONLY)
    overlay.config.preset.model, overlay.config.preset.quant = "blind", ""
    overlay.set_shot(a_shot())
    assert "cannot read images" in overlay._shot_refusal()


def test_a_vision_model_accepts_a_shot(overlay):
    overlay.set_catalog(VISION)
    overlay.config.preset.model, overlay.config.preset.quant = "seeing", ""
    overlay.set_shot(a_shot())
    assert overlay._shot_refusal() is None


def test_the_vision_guard_reads_the_selected_presets_model(overlay):
    overlay.set_catalog({**VISION, **TEXT_ONLY})
    overlay.config.preset.model, overlay.config.preset.quant = "seeing", ""
    blind = overlay.config.add_preset()
    blind.model = "blind"
    overlay.set_shot(a_shot())
    assert "blind cannot read images" in overlay._shot_refusal()


def test_switching_to_an_unreachable_backend_forgets_the_old_catalog(
    overlay, monkeypatch
):
    # The old Backend's catalog says nothing about the new one's Models; kept,
    # it would refuse (or wave through) a Shot on the wrong server's word.
    monkeypatch.setattr(ui, "fetch_catalog", lambda *a, **k: TEXT_ONLY)
    overlay.config.preset.model, overlay.config.preset.quant = "blind", ""
    overlay.refresh_catalog()
    wait_for(lambda: overlay.catalog == TEXT_ONLY)

    def unreachable(*_a, **_k):
        raise OSError("no route to host")

    monkeypatch.setattr(ui, "fetch_catalog", unreachable)
    elsewhere = overlay.config.add_preset()
    elsewhere.base_url = "http://elsewhere:1/v1"
    overlay.refresh_catalog()
    assert overlay.catalog == {}


def test_a_late_catalog_for_the_previous_preset_is_dropped(overlay, monkeypatch):
    release = threading.Event()
    delivered = []

    def fetch(preset, **_kwargs):
        if preset.base_url != "http://elsewhere:1/v1":
            release.wait(2)
            delivered.append("old")
            return VISION
        delivered.append("new")
        return TEXT_ONLY

    monkeypatch.setattr(ui, "fetch_catalog", fetch)
    overlay.refresh_catalog()
    overlay.config.add_preset().base_url = "http://elsewhere:1/v1"
    overlay.refresh_catalog()
    wait_for(lambda: overlay.catalog == TEXT_ONLY)

    release.set()
    wait_for(lambda: delivered == ["new", "old"])
    context = GLib.MainContext.default()
    while context.iteration(False):
        pass
    assert overlay.catalog == TEXT_ONLY


def test_a_question_goes_to_the_selected_preset_and_says_so(overlay, monkeypatch):
    sent = {}
    monkeypatch.setattr(
        ui, "stream_reply", lambda *a, **k: sent.setdefault("preset", a[0]) or ""
    )
    chosen = overlay.config.add_preset()
    overlay.config.rename_preset("Workstation")
    chosen.model, chosen.quant = "gemma", "q4"
    overlay.question_view.get_buffer().set_text("hello?")

    overlay.ask()
    assert overlay.status.get_text() == "Asking Workstation · gemma@q4…"
    for _ in range(200):
        if "preset" in sent:
            break
        time.sleep(0.01)

    assert sent.get("preset") == chosen


def test_an_unknown_model_is_not_second_guessed(overlay):
    overlay.set_catalog({})
    overlay.set_shot(a_shot())
    assert overlay._shot_refusal() is None


def test_closing_mid_stream_does_not_hand_a_discarded_shot_back(overlay):
    # Attach a Shot, send it, close the window while the request is in
    # flight, then have the request fail. The Shot was explicitly dismissed
    # and must not reappear to be sent with the next unrelated question.
    overlay.set_shot(a_shot())
    overlay._begin_turn("what is this?")
    turn = overlay._turn_id

    overlay.close_overlay()
    overlay._fail("Can't reach the server", turn)

    assert overlay.shot is None
    assert overlay._pending_shot is None
    assert overlay.conversation.is_empty


def test_a_reply_that_arrives_after_closing_is_discarded(overlay):
    overlay._begin_turn("question")
    turn = overlay._turn_id

    overlay.close_overlay()
    overlay._finish("an answer nobody is waiting for", turn)

    # An assistant message with no user message before it would make the next
    # request start [system, assistant, user], which some templates reject.
    assert overlay.conversation.is_empty
    assert not overlay._streaming


def test_a_reply_for_the_current_turn_is_kept(overlay):
    overlay._begin_turn("question")
    overlay._finish("a real answer", overlay._turn_id)

    assert [m["role"] for m in overlay.conversation.messages] == ["assistant"]
    assert overlay._last_reply == "a real answer"


def test_a_failed_turn_hands_back_the_question_and_the_shot(overlay):
    shot = a_shot()
    overlay.set_shot(shot)
    overlay.question_view.get_buffer().set_text("why does this fail?")
    overlay._begin_turn("why does this fail?")

    overlay._fail("Token rejected", overlay._turn_id)

    assert overlay.shot is shot
    buffer = overlay.question_view.get_buffer()
    text = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)
    assert text == "why does this fail?"


def test_capture_is_refused_while_a_reply_is_streaming(overlay):
    overlay._begin_turn("question")
    overlay.status.set_text("Asking…")

    overlay.capture()

    assert not overlay._capturing
    assert overlay.status.get_text() == "Asking…"


def test_a_capture_that_cannot_start_gives_the_window_back(overlay, monkeypatch):
    # No session bus or no xdg-desktop-portal: take_shot raises before
    # anything async begins, so nothing else would ever un-hide the Overlay.
    from overlai import ui

    def explode(*_args, **_kwargs):
        raise RuntimeError("no desktop portal available")

    monkeypatch.setattr(ui, "take_shot", explode)
    overlay.capture()

    assert not overlay._capturing
    assert "no desktop portal" in overlay.status.get_text()


# ---------- listening ----------


def a_transcript(*, speaker="SPEAKER_03", session_id="s1", centroid="c1"):
    return Transcript.from_payload(
        {
            "session_id": session_id,
            "turns": [
                {
                    "id": "e1",
                    "speaker": speaker,
                    "text": "the budget",
                    "timestamp": 1789048991.0,
                    "role": "sys",
                    "embedding_id": centroid,
                }
            ],
        }
    )


def test_a_transcript_is_attached_and_discarded(overlay):
    overlay.set_transcript(a_transcript())
    assert overlay.transcript is not None
    assert overlay.transcript_panel.get_visible()

    overlay.set_transcript(None)
    assert overlay.transcript is None
    assert not overlay.transcript_panel.get_visible()


def test_clearing_the_overlay_drops_the_transcript(overlay):
    overlay.set_transcript(a_transcript())
    overlay.clear()
    assert overlay.transcript is None


def test_an_unresolved_speaker_is_offered_for_naming(overlay):
    overlay.set_transcript(a_transcript(speaker="SPEAKER_03"))
    row = overlay.transcript_list.get_first_child().get_child()
    speaker = row.get_first_child().get_next_sibling()
    assert isinstance(speaker, Gtk.Button)


def test_a_named_speaker_is_not_offered_for_naming(overlay):
    overlay.set_transcript(a_transcript(speaker="Laurenz"))
    row = overlay.transcript_list.get_first_child().get_child()
    speaker = row.get_first_child().get_next_sibling()
    assert isinstance(speaker, Gtk.Label)


def test_a_speaker_with_no_voice_print_is_not_offered_for_naming(overlay):
    overlay.set_transcript(a_transcript(speaker="Unknown", centroid=None))
    row = overlay.transcript_list.get_first_child().get_child()
    speaker = row.get_first_child().get_next_sibling()
    assert isinstance(speaker, Gtk.Label)


def test_a_transcript_is_sent_with_the_first_question(overlay, monkeypatch):
    sent = {}
    monkeypatch.setattr(
        ui, "stream_reply", lambda *a, **k: sent.setdefault("messages", a[1]) or ""
    )
    overlay.set_transcript(a_transcript())
    overlay.question_view.get_buffer().set_text("what did they say?")

    overlay.ask()
    for _ in range(200):
        if "messages" in sent:
            break
        time.sleep(0.01)

    assert "messages" in sent, "the request never went out"
    assert "<transcript>" in sent["messages"][-1]["content"]
    assert "the budget" in sent["messages"][-1]["content"]


def test_the_mic_button_waits_for_a_probe_before_offering_a_listen(overlay):
    assert not overlay.mic_button.get_sensitive()
    assert "AudioAgent" in overlay.mic_button.get_tooltip_text()


def test_an_absent_audioagent_is_a_disabled_button_carrying_the_reason(overlay):
    overlay._apply_audio_status(
        AudioAgentStatus(False, "AudioAgent is not reachable: nope")
    )
    assert not overlay.mic_button.get_sensitive()
    assert "not reachable" in overlay.mic_button.get_tooltip_text()

    overlay._apply_audio_status(AudioAgentStatus(True, buffered_seconds=30.0))
    assert overlay.mic_button.get_sensitive()


def test_a_restore_re_probes_so_a_dead_audioagent_does_not_stay_offered(
    overlay, monkeypatch
):
    probes = []
    monkeypatch.setattr(overlay, "refresh_audio_status", lambda: probes.append(1))
    overlay.restore_overlay()
    assert probes == [1]


def test_listening_is_refused_while_a_reply_is_streaming(overlay):
    overlay._streaming = True
    overlay.listen_toggle()
    assert not overlay._listening


def test_a_listen_that_cannot_start_gives_the_window_back(overlay, monkeypatch):
    def explode(*_args, **_kwargs):
        raise AudioAgentDown("AudioAgent is not reachable")

    monkeypatch.setattr(ui, "listen_start", explode)
    overlay.listen_toggle()
    for _ in range(200):
        if not overlay._listening:
            break
        time.sleep(0.01)
        while GLib.main_context_default().pending():
            GLib.main_context_default().iteration(False)

    assert not overlay._listening
    assert "not reachable" in overlay.status.get_text()


def test_stopping_a_listen_that_never_started_recovers_the_button(overlay):
    overlay._listening = True
    overlay._listen_id = None
    overlay.listen_toggle()
    assert not overlay._listening


def test_stopping_while_the_listen_is_still_starting_does_not_orphan_it(
    overlay, monkeypatch
):
    """AudioAgent would otherwise record on to its own length cap.

    Pressing the hotkey twice inside the start round trip left the Listen open
    with the button showing idle, so the next press opened a second one.
    """
    stopped = []
    monkeypatch.setattr(
        ui, "listen_stop", lambda *a, **k: stopped.append(k.get("listen_id")) or None
    )

    overlay._listening = True
    overlay._starting = True
    overlay._stop_listening()  # the second press, before the id arrived
    assert not overlay._listening

    overlay._listen_began(Listening("abc123", 20.0, "standby"))
    for _ in range(200):
        if stopped:
            break
        time.sleep(0.01)
        while GLib.main_context_default().pending():
            GLib.main_context_default().iteration(False)

    assert stopped == ["abc123"], "the orphaned Listen was never stopped"


def test_naming_a_speaker_uses_the_turn_that_was_clicked(overlay, monkeypatch):
    """Two voice prints can wear one label; naming is permanent.

    Re-deriving the turn from the label sent the first matching entry_id and
    named the wrong person's voice.
    """
    sent = {}
    monkeypatch.setattr(ui, "rename_speaker", lambda *a, **k: sent.update(k) or None)
    transcript = Transcript.from_payload(
        {
            "session_id": "s1",
            "turns": [
                {
                    "id": "e1",
                    "speaker": "SPEAKER_03",
                    "text": "first voice",
                    "timestamp": 1789048991.0,
                    "role": "sys",
                    "embedding_id": "c2",
                },
                {
                    "id": "e2",
                    "speaker": "SPEAKER_03",
                    "text": "other voice",
                    "timestamp": 1789048995.0,
                    "role": "sys",
                    "embedding_id": "c9",
                },
            ],
        }
    )
    overlay.set_transcript(transcript)

    overlay._rename_speaker(transcript.turns[1], "Alice")
    for _ in range(200):
        if sent:
            break
        time.sleep(0.01)

    assert sent["entry_id"] == "e2"
    assert sent["name"] == "Alice"


def test_an_optimistic_rename_relabels_only_the_named_voice(overlay, monkeypatch):
    monkeypatch.setattr(ui, "rename_speaker", lambda *a, **k: None)
    overlay.set_transcript(
        Transcript.from_payload(
            {
                "session_id": "s1",
                "turns": [
                    {
                        "id": "e1",
                        "speaker": "SPEAKER_03",
                        "text": "one",
                        "timestamp": 1.0,
                        "role": "sys",
                        "embedding_id": "c2",
                    },
                    {
                        "id": "e2",
                        "speaker": "SPEAKER_03",
                        "text": "two",
                        "timestamp": 2.0,
                        "role": "sys",
                        "embedding_id": "c9",
                    },
                ],
            }
        )
    )

    overlay._speaker_renamed("c2", "SPEAKER_03", "Alice")

    assert [t.speaker for t in overlay.transcript.turns] == ["Alice", "SPEAKER_03"]


def test_shutting_down_ends_an_open_listen(overlay, monkeypatch):
    """Withdrawing the indicator without this leaves it recording, unseen."""
    stopped = []
    monkeypatch.setattr(
        ui, "listen_stop", lambda *a, **k: stopped.append(k.get("listen_id")) or None
    )
    overlay._listening = True
    overlay._listen_id = "abc123"

    overlay.abandon_listen()

    assert stopped == ["abc123"]
    assert not overlay._listening
