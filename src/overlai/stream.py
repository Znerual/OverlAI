"""Parsing the SSE stream and turning failures into plain language."""

import json

import httpx

from .config import API_KEY_ENV


class BackendError(Exception):
    """An error the server reported, either in a body or mid-stream."""


def parse_sse_line(line: str) -> str | None:
    """Extract displayable text from one SSE line, or None if it carries none.

    Reasoning content is dropped here as well as being suppressed by request,
    since it must never reach the Reply pane or the clipboard.
    """
    line = line.strip()
    if not line.startswith("data:"):
        return None
    payload = line[len("data:") :].strip()
    if not payload or payload == "[DONE]":
        return None

    try:
        parsed = json.loads(payload)
    except json.JSONDecodeError:
        return None

    error = parsed.get("error")
    if error:
        message = error.get("message") if isinstance(error, dict) else str(error)
        raise BackendError(message or "The server reported an unspecified error.")

    choices = parsed.get("choices") or []
    if not choices:
        return None
    # A null delta is how several servers mark the terminating chunk.
    return (choices[0].get("delta") or {}).get("content") or None


def describe_error(error: Exception) -> str:
    """A one-line diagnosis aimed at whoever has to fix it."""
    if isinstance(error, BackendError):
        return str(error)

    if isinstance(error, httpx.HTTPStatusError):
        status = error.response.status_code
        if status in (401, 403):
            return (
                f"Token rejected ({status}). Check api_key in the config file "
                f"or ${API_KEY_ENV}."
            )
        if status == 404:
            return (
                "Model not loaded on the server (404). Pick another model in "
                "settings, or load it in LM Studio."
            )
        detail = _server_message(error.response)
        return f"Server returned {status}{f': {detail}' if detail else '.'}"

    if isinstance(error, httpx.TimeoutException):
        return "Request timed out. The model may still be loading on the server."

    if isinstance(error, httpx.TransportError):
        host = _host_of(error)
        return f"Can't reach {host} — VPN connected?"

    return f"{type(error).__name__}: {error}"


def _host_of(error: httpx.HTTPError) -> str:
    try:
        url = error.request.url
    except RuntimeError:
        return "the server"
    return f"{url.host}:{url.port}" if url.port else str(url.host)


def _server_message(response: httpx.Response) -> str:
    try:
        error = response.json().get("error")
    except (ValueError, AttributeError):
        return response.text.strip()[:200]
    if isinstance(error, dict):
        return str(error.get("message", "")).strip()
    return str(error or "").strip()
