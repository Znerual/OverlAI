"""Scenario tests for the Overlay's turn bookkeeping.

These particular behaviours are ones a review found broken by inspection and
they are cheap to pin down. Raven runs headless here (no window system, no
GPU), so they need no display.
"""

import ctypes
import os
import threading
import time

import pytest
from test_shot import png_bytes

from overlai import settings as settings_module
from overlai import ui
from overlai import widgets as w
from overlai.audioagent import AudioAgentDown, AudioAgentStatus, Listening
from overlai.document import Document
from overlai.indicator import Indicator
from overlai.models import ModelInfo
from overlai.rv import r, start
from overlai.shot import Shot
from overlai.transcript import Transcript
from overlai.ui import Overlay

VISION = {"seeing": ModelInfo("seeing", [], True, frozenset({""}))}
TEXT_ONLY = {"blind": ModelInfo("blind", [], False, frozenset({""}))}


@pytest.fixture(scope="session")
def raven():
    start(headless=True)
    yield
    r.Rshutdown()


def _unreachable_backend(*_args, **_kwargs):
    raise ConnectionError("no Backend in tests")


def _absent_audioagent(*_args, **_kwargs):
    return AudioAgentStatus(False, "AudioAgent is not reachable in tests")


@pytest.fixture
def overlay(raven, tmp_path, monkeypatch):
    # A real indicator would pop "listening" notifications on the desktop
    # running the tests.
    monkeypatch.setattr(ui, "build_indicator", lambda *_actions: Indicator(None))
    # The Overlay and Settings probe AudioAgent and fetch the catalog in
    # worker threads. Left real, they reach whatever runs on this machine, and
    # threads still building an httpx client when pytest exits crash it inside
    # OpenSSL's exit-time cleanup. Tests that need an answer patch over these.
    for module in (ui, settings_module):
        monkeypatch.setattr(module, "probe", _absent_audioagent)
        monkeypatch.setattr(module, "fetch_catalog", _unreachable_backend)
    before = set(threading.enumerate())
    window = Overlay(None, str(tmp_path / "config.toml"))
    yield window
    for thread in set(threading.enumerate()) - before:
        thread.join(timeout=5)
    r.Rwindow_destroy(window.window)


def pump() -> None:
    """Run what worker threads handed to the UI thread."""
    r.Rdraw_frame()


def wait_for(condition, *, seconds: float = 2.0) -> None:
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        pump()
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
    pump()
    assert overlay.catalog == TEXT_ONLY


def test_a_question_goes_to_the_selected_preset_and_says_so(overlay, monkeypatch):
    sent = {}
    monkeypatch.setattr(
        ui, "stream_reply", lambda *a, **k: sent.setdefault("preset", a[0]) or ""
    )
    chosen = overlay.config.add_preset()
    overlay.config.rename_preset("Workstation")
    chosen.model, chosen.quant = "gemma", "q4"
    overlay.question_view.set_text("hello?")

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
    overlay.question_view.set_text("why does this fail?")
    overlay._begin_turn("why does this fail?")

    overlay._fail("Token rejected", overlay._turn_id)

    assert overlay.shot is shot
    assert overlay.question_view.get_text() == "why does this fail?"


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

    # The failure comes back from the GLib thread like any portal answer.
    wait_for(lambda: not overlay._capturing)
    assert "no desktop portal" in overlay.status.get_text()


def late_capture(overlay, monkeypatch):
    """Start a Capture the portal has failed, whose file may still arrive."""
    calls = []
    monkeypatch.setattr(ui, "take_shot", lambda *args: calls.append(args))
    overlay.capture()
    wait_for(lambda: calls)
    on_done, cancellable, on_late = calls[0]
    on_late()
    wait_for(lambda: overlay._capture_late)
    return on_done, cancellable


def test_a_late_shot_is_attached_to_the_restored_overlay(overlay, monkeypatch):
    on_done, _cancellable = late_capture(overlay, monkeypatch)
    assert overlay.get_visible()

    shot = a_shot()
    on_done(shot, None)
    wait_for(lambda: not overlay._capturing)

    assert overlay.shot is shot
    assert "Screenshot attached" in overlay.status.get_text()


def test_a_late_shot_does_not_bring_back_a_hidden_overlay(overlay, monkeypatch):
    on_done, cancellable = late_capture(overlay, monkeypatch)
    overlay.toggle()
    assert not overlay.get_visible()
    assert not cancellable.is_cancelled()

    shot = a_shot()
    on_done(shot, None)
    wait_for(lambda: not overlay._capturing)

    assert overlay.shot is shot
    assert not overlay.get_visible()


def test_a_late_shot_does_not_land_on_a_cleared_sheet(overlay, monkeypatch):
    on_done, cancellable = late_capture(overlay, monkeypatch)
    overlay.close_overlay()
    assert cancellable.is_cancelled()

    on_done(a_shot(), None)
    wait_for(lambda: not overlay._capturing)

    assert overlay.shot is None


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
    [speaker] = overlay.speaker_widgets()
    assert isinstance(speaker, w.Button)


def test_a_named_speaker_is_not_offered_for_naming(overlay):
    overlay.set_transcript(a_transcript(speaker="Laurenz"))
    [speaker] = overlay.speaker_widgets()
    assert isinstance(speaker, w.Label)


def test_a_speaker_with_no_voice_print_is_not_offered_for_naming(overlay):
    overlay.set_transcript(a_transcript(speaker="Unknown", centroid=None))
    [speaker] = overlay.speaker_widgets()
    assert isinstance(speaker, w.Label)


def test_a_transcript_is_sent_with_the_first_question(overlay, monkeypatch):
    sent = {}
    monkeypatch.setattr(
        ui, "stream_reply", lambda *a, **k: sent.setdefault("messages", a[1]) or ""
    )
    overlay.set_transcript(a_transcript())
    overlay.question_view.set_text("what did they say?")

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
        pump()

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
        pump()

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


# ---------- raven port ----------


def test_the_glass_style_is_chosen_in_settings_and_kept(overlay):
    from overlai.config import load_config
    from overlai.theme import GLASS_STYLES

    overlay.open_settings()
    settings = overlay.settings
    settings.glass_style_combo.set_selected(list(GLASS_STYLES).index("tinted"))
    settings.apply()

    assert overlay.config.glass_style == "tinted"
    assert load_config(overlay.config_path).glass_style == "tinted"


def test_a_copied_reply_lands_on_the_clipboard(overlay):
    overlay._begin_turn("question")
    overlay._finish("**bold** answer", overlay._turn_id)

    # Headless Raven keeps the clipboard in-process, as text: the HTML half
    # is the window system's business (checked by hand with wl-paste).
    assert r.Rclipboard_get_text() == "**bold** answer"
    assert overlay.status.get_text() == "Copied to clipboard."


def test_our_own_reply_does_not_come_back_as_context(overlay):
    overlay._begin_turn("question")
    overlay._finish("the model's answer", overlay._turn_id)
    overlay.context_view.set_text("what the user pasted")

    overlay._apply_clipboard()

    assert overlay.context_view.get_text() == "what the user pasted"


def test_deleting_a_preset_offers_an_undo(overlay):
    overlay.config.add_preset()
    overlay.config.rename_preset("Second")
    overlay.open_settings()
    settings = overlay.settings

    settings._confirm_delete()
    assert [p.name for p in overlay.config.presets] == ["LM Studio"]
    assert settings.toast.get_visible()

    settings.toast_button.click()
    assert [p.name for p in overlay.config.presets] == ["LM Studio", "Second"]
    assert not settings.toast.get_visible()


# ------------------------------------------------------------------- files


def a_document(name: str = "notes.txt", text: str = "buy milk") -> Document:
    return Document(name, text)


def drop_event(phase, *, paths=(), text=None):
    event = r.RDropEvent()
    event.phase = phase
    encoded = [os.fsencode(path) for path in paths]
    array = (ctypes.c_char_p * max(1, len(encoded)))(*encoded)
    event.paths = ctypes.cast(array, ctypes.POINTER(ctypes.c_char_p))
    event.path_count = len(encoded)
    event.text = text.encode() if text is not None else None
    # The array must outlive the event; keep it on the struct.
    event._keep = array
    return event


def test_a_hovering_drag_is_accepted_so_the_window_lights_up(overlay):
    assert overlay._on_drop(drop_event(r.R_DROP_ENTER))
    assert overlay._on_drop(drop_event(r.R_DROP_MOVE))


def test_dropped_files_are_read_and_attached(overlay, tmp_path):
    notes = tmp_path / "notes.txt"
    notes.write_text("buy milk")
    picture = tmp_path / "chart.png"
    picture.write_bytes(png_bytes(40, 30))

    assert overlay._on_drop(
        drop_event(r.R_DROP_DROPPED, paths=[str(notes), str(picture)])
    )
    wait_for(lambda: overlay.documents and overlay.shot is not None)

    assert overlay.documents == [Document("notes.txt", "buy milk")]
    assert overlay.documents_panel.get_visible()
    assert "1 file attached." in overlay.status.get_text()


def test_a_file_that_cannot_be_read_says_why(overlay, tmp_path):
    binary = tmp_path / "program"
    binary.write_bytes(b"\x00\x01")

    overlay.add_files([str(binary)])
    wait_for(lambda: "not a text file" in overlay.status.get_text())

    assert overlay.documents == []


def test_the_same_file_twice_is_attached_once(overlay, tmp_path):
    notes = tmp_path / "notes.txt"
    notes.write_text("buy milk")

    overlay.add_files([str(notes)])
    wait_for(lambda: overlay.documents)
    overlay.add_files([str(notes)])
    wait_for(lambda: overlay.status.get_text() == "Already attached.")

    assert len(overlay.documents) == 1


def test_dropped_text_joins_the_context(overlay):
    overlay.context_view.set_text("first")

    overlay._on_drop(drop_event(r.R_DROP_DROPPED, text="second"))

    assert overlay.context_view.get_text() == "first\n\nsecond"


def test_files_read_after_a_clear_are_not_attached(overlay, tmp_path):
    notes = tmp_path / "notes.txt"
    notes.write_text("buy milk")
    sheet = overlay._sheet_id

    overlay.clear()
    overlay._files_read([a_document()], [], sheet)

    assert overlay.documents == []


def test_a_document_is_sent_with_its_question_and_kept_in_history(
    overlay, monkeypatch
):
    sent = {}
    monkeypatch.setattr(
        ui, "stream_reply", lambda *a, **k: sent.setdefault("messages", a[1]) or ""
    )
    overlay.set_documents([a_document()])
    overlay.question_view.set_text("what do I need?")

    overlay.ask()
    wait_for(lambda: "messages" in sent)

    assert '<document name="notes.txt">' in sent["messages"][-1]["content"]
    # Sent once, then part of the history rather than still attached.
    assert overlay.documents == []
    assert not overlay.documents_panel.get_visible()
    assert "buy milk" in overlay.conversation.messages[0]["content"]


def test_a_failed_turn_hands_the_documents_back(overlay):
    document = a_document()
    overlay.set_documents([document])
    overlay._begin_turn("what is this?")
    later = a_document("later.txt", "added mid-request")
    overlay.set_documents([later])

    overlay._fail("Can't reach the server", overlay._turn_id)

    assert overlay.documents == [document, later]


def test_clearing_drops_the_documents(overlay):
    overlay.set_documents([a_document()])

    overlay.clear()

    assert overlay.documents == []
    assert not overlay.documents_panel.get_visible()


def test_removing_one_document_keeps_the_others(overlay):
    first, second = a_document("a.txt", "a"), a_document("b.txt", "b")
    overlay.set_documents([first, second])

    overlay._remove_document(first)

    assert overlay.documents == [second]
