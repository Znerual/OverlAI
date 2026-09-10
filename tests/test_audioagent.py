"""The AudioAgent client: everything OverlAI knows about the audio side."""

import httpx
import pytest

from overlai.audioagent import (
    AudioAgentDown,
    AudioAgentError,
    listen_start,
    listen_stop,
    probe,
    rename_speaker,
)

BASE = "http://localhost:8010"


def transport(handler):
    return httpx.MockTransport(handler)


def replying(body, status_code=200):
    def handler(request):
        handler.request = request
        return httpx.Response(status_code, json=body)

    handler.request = None
    return handler


def test_a_reachable_agent_in_standby_can_be_listened_to():
    handler = replying(
        {
            "standby": True,
            "models_loaded": False,
            "buffered_seconds": 27.5,
            "listening": None,
            "errors": [],
        }
    )

    status = probe(BASE, transport=transport(handler))

    assert status.available
    assert status.buffered_seconds == 27.5
    assert not status.listening


def test_an_agent_with_standby_off_cannot_serve_a_preroll():
    handler = replying({"standby": False, "buffered_seconds": 0.0, "errors": []})

    status = probe(BASE, transport=transport(handler))

    assert not status.available
    assert "standby" in status.reason.lower()


def test_an_unreachable_agent_is_simply_unavailable():
    def refuse(request):
        raise httpx.ConnectError("nope", request=request)

    status = probe(BASE, transport=transport(refuse))

    assert not status.available
    assert status.reason


# ---------- a Listen ----------


def test_starting_a_listen_reports_the_preroll_it_actually_got():
    handler = replying(
        {
            "status": "ok",
            "listen_id": "abc123",
            "source": "standby",
            "preroll_seconds": 12.5,
        }
    )

    listening = listen_start(
        BASE, preroll_seconds=30.0, transport=transport(handler)
    )

    assert listening.listen_id == "abc123"
    assert listening.preroll_seconds == 12.5
    assert handler.request.url.path == "/api/listen/start"


def test_a_listen_started_with_an_empty_buffer_says_so():
    handler = replying(
        {"status": "ok", "listen_id": "a", "source": "standby", "preroll_seconds": 0.0}
    )

    listening = listen_start(BASE, transport=transport(handler))

    assert listening.short_preroll


def test_a_listen_against_a_live_recording_is_not_a_short_preroll():
    handler = replying(
        {"status": "ok", "listen_id": "a", "source": "session", "preroll_seconds": 0.0}
    )

    assert not listen_start(BASE, transport=transport(handler)).short_preroll


def test_a_refused_listen_raises_with_the_reason():
    handler = replying({"status": "error", "message": "A Listen is already open (x)"})

    with pytest.raises(AudioAgentError, match="already open"):
        listen_start(BASE, transport=transport(handler))


def test_an_unreachable_agent_raises_down_not_error():
    def refuse(request):
        raise httpx.ConnectError("nope", request=request)

    with pytest.raises(AudioAgentDown):
        listen_start(BASE, transport=transport(refuse))


def test_stopping_a_listen_returns_a_transcript():
    handler = replying(
        {
            "status": "ok",
            "session_id": "s1",
            "capped": False,
            "turns": [
                {
                    "id": "e1",
                    "speaker": "Bob",
                    "text": "the budget",
                    "timestamp": 1789048991.0,
                    "role": "sys",
                    "embedding_id": "c1",
                }
            ],
        }
    )

    transcript = listen_stop(BASE, listen_id="abc123", transport=transport(handler))

    assert [t.text for t in transcript.turns] == ["the budget"]
    assert transcript.session_id == "s1"
    assert handler.request.url.path == "/api/listen/abc123/stop"


# ---------- naming a speaker ----------


def test_naming_a_speaker_names_the_voice_print_behind_one_turn():
    handler = replying({"status": "ok"})

    rename_speaker(
        BASE,
        session_id="s1",
        entry_id="e1",
        speaker="SPEAKER_03",
        name="Alice",
        transport=transport(handler),
    )

    import json

    body = json.loads(handler.request.content)
    assert body["entry_id"] == "e1"
    assert body["new_name"] == "Alice"
    # rename_all would rename every voice that went unrecognised together.
    assert body["rename_all"] is False


def test_a_refused_rename_raises():
    handler = replying({"status": "error", "message": "Session not found"})

    with pytest.raises(AudioAgentError, match="Session not found"):
        rename_speaker(
            BASE,
            session_id="gone",
            entry_id="e1",
            speaker="SPEAKER_03",
            name="Alice",
            transport=transport(handler),
        )


def test_a_refused_listen_reports_the_servers_reason_not_a_dead_server():
    """raise_for_status raises an httpx.HTTPError subclass.

    Catching that as "not reachable" told the user AudioAgent was down when it
    had answered, with a reason, and refused.
    """
    handler = replying(
        {"status": "error", "message": "A Listen is already open (abc)"},
        status_code=409,
    )

    with pytest.raises(AudioAgentError) as raised:
        listen_start(BASE, transport=transport(handler))

    assert not isinstance(raised.value, AudioAgentDown)
    assert "already open" in str(raised.value)


def test_a_server_error_with_no_readable_body_still_says_what_happened():
    def broken(request):
        return httpx.Response(500, text="<html>nope</html>")

    with pytest.raises(AudioAgentError, match="500"):
        listen_start(BASE, transport=transport(broken))
