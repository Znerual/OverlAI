"""Talking to a Preset's Backend over the OpenAI-compatible API.

Deliberately synchronous: the UI runs these in a worker thread and marshals
deltas back with ``GLib.idle_add``, which is less machinery than driving an
async client from inside the GTK main loop.
"""

from collections.abc import Callable

import httpx

from .config import DEFAULT_TIMEOUT, Preset
from .models import ModelInfo, catalog_from_v0, catalog_from_v1, group_models
from .stream import parse_sse_line
from .think import ThinkStripper


def _client(
    preset: Preset, timeout: float, transport=None, base_url: str | None = None
) -> httpx.Client:
    headers = {"Content-Type": "application/json"}
    if preset.api_key:
        headers["Authorization"] = f"Bearer {preset.api_key}"
    return httpx.Client(
        base_url=base_url or preset.base_url,
        headers=headers,
        timeout=timeout,
        transport=transport,
    )


def v0_url(base_url: str) -> str | None:
    """LM Studio's own API, which sits beside the OpenAI-compatible one.

    Returns None when the base URL is not the ``/v1`` shape we can rewrite,
    in which case there is nothing to try and we go straight to the fallback.
    """
    base_url = base_url.rstrip("/")
    if not base_url.endswith("/v1"):
        return None
    return base_url[: -len("/v1")] + "/api/v0"


def stream_reply(
    preset: Preset,
    messages: list[dict[str, str]],
    *,
    on_delta: Callable[[str], None],
    should_cancel: Callable[[], bool] | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    transport=None,
) -> str:
    """Stream one Reply, calling ``on_delta`` with each displayable fragment.

    Returns the Reply assembled so far, which is also what a cancelled request
    leaves behind: whatever arrived is worth keeping.
    """
    payload = {
        "model": preset.model_id,
        "messages": messages,
        "temperature": preset.temperature,
        "max_tokens": preset.max_tokens,
        "stream": True,
        # Qwen3 and friends read this to skip Thinking entirely; servers that
        # don't understand it ignore it, and think.py catches the leftovers.
        "chat_template_kwargs": {"enable_thinking": preset.thinking},
    }

    stripper = ThinkStripper()
    collected: list[str] = []

    def emit(text: str) -> None:
        if text:
            collected.append(text)
            on_delta(text)

    with (
        _client(preset, timeout, transport) as client,
        client.stream("POST", "/chat/completions", json=payload) as response,
    ):
        if response.status_code >= 400:
            response.read()
            response.raise_for_status()
        for line in response.iter_lines():
            if should_cancel is not None and should_cancel():
                return "".join(collected)
            emit(stripper.feed(parse_sse_line(line) or ""))

    emit(stripper.flush())
    return "".join(collected)


def fetch_models(
    preset: Preset, *, timeout: float = DEFAULT_TIMEOUT, transport=None
) -> dict[str, list[str]]:
    """Ask the Backend which Models it has, grouped by Quant."""
    with _client(preset, timeout, transport) as client:
        response = client.get("/models")
        response.raise_for_status()
        return group_models(response.json())


def fetch_catalog(
    preset: Preset, *, timeout: float = DEFAULT_TIMEOUT, transport=None
) -> dict[str, ModelInfo]:
    """The Models, with vision support and residency where the server says.

    LM Studio's ``/api/v0/models`` is tried first because only it reports the
    type a Shot needs to be guarded against, and which Quants are resident.
    Anything else about that endpoint failing is not an error: we fall back to
    the portable ``/v1/models`` and leave vision support unknown.
    """
    url = v0_url(preset.base_url)
    if url:
        try:
            with _client(preset, timeout, transport, base_url=url) as client:
                response = client.get("/models")
                response.raise_for_status()
                catalog = catalog_from_v0(response.json())
            if catalog:
                return catalog
        except (httpx.HTTPError, ValueError):
            pass

    with _client(preset, timeout, transport) as client:
        response = client.get("/models")
        response.raise_for_status()
        return catalog_from_v1(response.json())
