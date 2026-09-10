"""The client for AudioAgent, the service that owns the microphone.

OverlAI holds no audio, loads no models and stores no voice prints: it asks for
a Transcript and displays it. Everything OverlAI knows about the audio side
goes through this module.

Synchronous like ``chat``, for the same reason: the UI runs it in a worker
thread and marshals results back with ``GLib.idle_add``.

See docs/adr/0010-transcripts-come-from-audioagent.md.
"""

from dataclasses import dataclass

import httpx

from .transcript import Transcript

# AudioAgent can only capture the machine it runs on, so a remote endpoint
# would transcribe the wrong room. It binds 0.0.0.0:8010 anyway.
DEFAULT_ENDPOINT = "http://localhost:8010"

# AudioAgent sizes its ring buffer to this, so asking for more gets less.
MAX_PREROLL_SECONDS = 300.0

# A status poll must not make the Overlay wait; a stop must wait as long as the
# transcription takes, which the Listen cap bounds.
PROBE_TIMEOUT = 1.5
START_TIMEOUT = 10.0


class AudioAgentError(Exception):
    """AudioAgent answered, and the answer was no."""


class AudioAgentDown(AudioAgentError):
    """AudioAgent could not be reached at all."""


@dataclass(frozen=True)
class AudioAgentStatus:
    available: bool
    reason: str = ""
    buffered_seconds: float = 0.0
    models_loaded: bool = False
    listening: str | None = None

    @property
    def preroll_hint(self) -> str:
        return f"{self.buffered_seconds:.0f}s buffered"


def _client(endpoint: str, timeout: float, transport=None) -> httpx.Client:
    return httpx.Client(
        base_url=endpoint.rstrip("/"),
        headers={"Content-Type": "application/json"},
        timeout=timeout,
        transport=transport,
    )


def probe(
    endpoint: str = DEFAULT_ENDPOINT, *, transport=None, timeout: float = PROBE_TIMEOUT
) -> AudioAgentStatus:
    """Whether a Listen can be offered at all, and why not when it cannot.

    Never raises: an absent AudioAgent is a disabled control, not an error.
    """
    try:
        with _client(endpoint, timeout, transport) as client:
            body = client.get("/api/status").json()
    except (httpx.HTTPError, ValueError) as error:
        return AudioAgentStatus(False, f"AudioAgent is not reachable: {error}")

    if not body.get("standby"):
        return AudioAgentStatus(
            False,
            "AudioAgent is running with standby off, so there is no buffered audio",
        )
    return AudioAgentStatus(
        available=True,
        buffered_seconds=float(body.get("buffered_seconds") or 0.0),
        models_loaded=bool(body.get("models_loaded")),
        listening=body.get("listening"),
    )


def _post(endpoint: str, path: str, payload, timeout: float, transport) -> dict:
    try:
        with _client(endpoint, timeout, transport) as client:
            response = client.post(path, json=payload)
            response.raise_for_status()
            body = response.json()
    except httpx.HTTPStatusError as error:
        # A status error means AudioAgent answered and refused. Reported as
        # unreachable it would send the user looking for a dead service, and
        # the reason it gave would be thrown away - HTTPStatusError is an
        # httpx.HTTPError, so this must be caught first.
        raise AudioAgentError(_refusal(error)) from error
    except httpx.HTTPError as error:
        raise AudioAgentDown(f"AudioAgent is not reachable: {error}") from error
    except ValueError as error:
        raise AudioAgentError(
            f"AudioAgent sent something unreadable: {error}"
        ) from error

    if body.get("status") == "error":
        raise AudioAgentError(body.get("message") or "AudioAgent refused")
    return body


def _refusal(error: httpx.HTTPStatusError) -> str:
    """What AudioAgent said when it refused, or failing that, the status."""
    try:
        message = error.response.json().get("message")
    except ValueError:
        message = None
    status = error.response.status_code
    return message or f"AudioAgent refused with HTTP {status}"


@dataclass(frozen=True)
class Listening:
    """An open Listen: its id, and the Pre-roll it actually got."""

    listen_id: str
    preroll_seconds: float = 0.0
    source: str = "standby"

    @property
    def short_preroll(self) -> bool:
        """Whether the Pre-roll came back shorter than a useful lookback.

        A restart empties the ring buffer, so asking for 30 s shortly after one
        gets whatever exists. Better said out loud than silently missing.
        """
        return self.source == "standby" and self.preroll_seconds < 1.0


def listen_start(
    endpoint: str = DEFAULT_ENDPOINT,
    *,
    preroll_seconds: float = 30.0,
    transport=None,
    timeout: float = START_TIMEOUT,
) -> Listening:
    body = _post(
        endpoint,
        "/api/listen/start",
        {"preroll_seconds": preroll_seconds},
        timeout,
        transport,
    )
    return Listening(
        listen_id=body["listen_id"],
        preroll_seconds=float(body.get("preroll_seconds") or 0.0),
        source=body.get("source") or "standby",
    )


def listen_stop(
    endpoint: str = DEFAULT_ENDPOINT,
    *,
    listen_id: str,
    transport=None,
    timeout: float = 300.0,
) -> Transcript:
    """End a Listen and wait for its Transcript.

    Blocking on purpose: the point of stopping is to get the Transcript, and
    the wait is bounded by AudioAgent's own length cap.
    """
    body = _post(endpoint, f"/api/listen/{listen_id}/stop", None, timeout, transport)
    return Transcript.from_payload(body)


def rename_speaker(
    endpoint: str = DEFAULT_ENDPOINT,
    *,
    session_id: str,
    entry_id: str,
    speaker: str,
    name: str,
    transport=None,
    timeout: float = 15.0,
) -> None:
    """Name the voice print behind one Turn.

    Addressed by the Turn, not by the label shown: AudioAgent resolves the
    Turn's voice print and renames *that*, so the name sticks to the voice.
    Renaming the label instead (``rename_all``) would rename every voice that
    ever went unrecognised together, which is the opposite of what naming
    ``SPEAKER_03`` means.

    Permanent, and it applies to the voice print itself - every later
    recognition of that voice - plus the entries of this session. Entries
    already stored in *other* sessions keep the label they were written with.
    """
    _post(
        endpoint,
        "/api/rename",
        {
            "session_id": session_id,
            "entry_id": entry_id,
            "old_name": speaker,
            "new_name": name,
            "rename_all": False,
        },
        timeout,
        transport,
    )
