import httpx
import pytest

from overlai.stream import BackendError, describe_error, parse_sse_line


def test_a_content_delta_yields_its_text():
    line = (
        'data: {"choices":[{"delta":{"content":"hi"},"finish_reason":null}]}'
    )
    assert parse_sse_line(line) == "hi"


def test_reasoning_content_is_discarded():
    line = 'data: {"choices":[{"delta":{"reasoning_content":"musing"}}]}'
    assert parse_sse_line(line) is None


def test_the_done_sentinel_yields_nothing():
    assert parse_sse_line("data: [DONE]") is None


def test_blank_lines_and_comments_yield_nothing():
    assert parse_sse_line("") is None
    assert parse_sse_line(": keep-alive") is None


def test_malformed_json_is_ignored_rather_than_raising():
    assert parse_sse_line("data: {not json") is None


def test_a_delta_without_content_yields_nothing():
    assert parse_sse_line('data: {"choices":[{"delta":{}}]}') is None


def test_an_error_payload_in_the_stream_raises():
    with pytest.raises(BackendError) as excinfo:
        parse_sse_line('data: {"error":{"message":"model not found"}}')
    assert "model not found" in str(excinfo.value)


def test_a_refused_connection_mentions_the_host_and_suggests_the_network():
    request = httpx.Request("POST", "http://10.103.251.185:11242/v1/chat/completions")
    message = describe_error(httpx.ConnectError("refused", request=request))
    assert "10.103.251.185:11242" in message
    assert "VPN" in message


def test_a_timeout_is_named_as_such():
    request = httpx.Request("POST", "http://host:1/v1/chat/completions")
    assert "timed out" in describe_error(httpx.ReadTimeout("slow", request=request))


def test_a_401_points_at_the_token_not_the_network():
    request = httpx.Request("POST", "http://host:1/v1/chat/completions")
    error = httpx.HTTPStatusError(
        "401",
        request=request,
        response=httpx.Response(401, request=request, text="no token"),
    )
    message = describe_error(error)
    assert "token" in message.lower()
    assert "LM_STUDIO_API_KEY" in message


def test_a_404_is_reported_as_a_model_that_is_not_loaded():
    request = httpx.Request("POST", "http://host:1/v1/chat/completions")
    error = httpx.HTTPStatusError(
        "404",
        request=request,
        response=httpx.Response(404, request=request, text="model not found"),
    )
    assert "not loaded" in describe_error(error).lower()


def test_a_backend_error_is_reported_verbatim():
    assert describe_error(BackendError("kaboom")) == "kaboom"


def test_a_null_delta_on_the_final_chunk_is_not_an_error():
    # Several OpenAI-compatible servers send this as the terminating chunk;
    # raising here would discard a reply that had already streamed in full.
    line = 'data: {"choices":[{"delta":null,"finish_reason":"stop"}]}'
    assert parse_sse_line(line) is None
