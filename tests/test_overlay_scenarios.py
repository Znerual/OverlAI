"""Scenario tests for the Overlay's turn bookkeeping.

The GTK layer is deliberately thin, but these particular behaviours are ones a
review found broken by inspection and they are cheap to pin down. They need a
display, so they skip where there isn't one.
"""

import time

import pytest

gi = pytest.importorskip("gi")
gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk

if not Gtk.init_check():
    pytest.skip("no display available", allow_module_level=True)

from test_shot import png_bytes

from overlai import ui
from overlai.audioagent import AudioAgentDown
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
    overlay.config.model, overlay.config.quant = "blind", ""
    overlay.set_shot(a_shot())
    assert "cannot read images" in overlay._shot_refusal()


def test_a_vision_model_accepts_a_shot(overlay):
    overlay.set_catalog(VISION)
    overlay.config.model, overlay.config.quant = "seeing", ""
    overlay.set_shot(a_shot())
    assert overlay._shot_refusal() is None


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
