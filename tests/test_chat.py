import httpx
import pytest

from overlai.chat import fetch_catalog, fetch_models, stream_reply, v0_url
from overlai.config import Preset
from overlai.stream import BackendError

MESSAGES = [{"role": "user", "content": "hi"}]


def sse(*payloads):
    body = "".join(f"data: {p}\n\n" for p in payloads) + "data: [DONE]\n\n"
    return httpx.Response(200, text=body)


def transport(handler):
    return httpx.MockTransport(handler)


def collect(handler, preset=None, **kwargs):
    seen = []
    reply = stream_reply(
        preset or Preset(api_key="tok"),
        MESSAGES,
        on_delta=seen.append,
        transport=transport(handler),
        **kwargs,
    )
    return reply, seen


def test_deltas_are_streamed_and_the_full_reply_returned():
    def handler(request):
        return sse(
            '{"choices":[{"delta":{"content":"he"}}]}',
            '{"choices":[{"delta":{"content":"llo"}}]}',
        )

    reply, seen = collect(handler)
    assert reply == "hello"
    assert seen == ["he", "llo"]


def test_thinking_is_stripped_from_the_stream_even_across_chunks():
    def handler(request):
        return sse(
            '{"choices":[{"delta":{"content":"<thi"}}]}',
            '{"choices":[{"delta":{"content":"nk>musing</think>ans"}}]}',
            '{"choices":[{"delta":{"content":"wer"}}]}',
        )

    reply, seen = collect(handler)
    assert reply == "answer"
    assert "".join(seen) == "answer"


def test_the_request_carries_the_model_id_and_sampling_settings():
    captured = {}

    def handler(request):
        captured.update(request.read() and __import__("json").loads(request.read()))
        captured["auth"] = request.headers.get("authorization")
        captured["url"] = str(request.url)
        return sse('{"choices":[{"delta":{"content":"x"}}]}')

    collect(
        handler,
        Preset(
            base_url="http://elsewhere:9/v1",
            api_key="tok",
            model="gemma-4-31b-it",
            quant="",
            max_tokens=64,
        ),
    )
    assert captured["model"] == "gemma-4-31b-it"
    assert captured["temperature"] == pytest.approx(0.3)
    assert captured["max_tokens"] == 64
    assert captured["stream"] is True
    assert captured["auth"] == "Bearer tok"
    assert captured["url"] == "http://elsewhere:9/v1/chat/completions"


def test_thinking_is_disabled_at_the_request_level_by_default():
    captured = {}

    def handler(request):
        captured.update(__import__("json").loads(request.read()))
        return sse('{"choices":[{"delta":{"content":"x"}}]}')

    collect(handler, Preset(thinking=False))
    assert captured["chat_template_kwargs"] == {"enable_thinking": False}


def test_enabling_thinking_asks_the_server_for_it():
    captured = {}

    def handler(request):
        captured.update(__import__("json").loads(request.read()))
        return sse('{"choices":[{"delta":{"content":"x"}}]}')

    collect(handler, Preset(thinking=True))
    assert captured["chat_template_kwargs"] == {"enable_thinking": True}


def test_a_rejected_token_raises_a_status_error():
    def handler(request):
        return httpx.Response(401, json={"error": {"message": "no token"}})

    with pytest.raises(httpx.HTTPStatusError):
        collect(handler)


def test_an_error_mid_stream_raises_a_backend_error():
    def handler(request):
        return sse(
            '{"choices":[{"delta":{"content":"partial"}}]}',
            '{"error":{"message":"out of memory"}}',
        )

    with pytest.raises(BackendError, match="out of memory"):
        collect(handler)


def test_cancellation_stops_consuming_the_stream():
    def handler(request):
        return sse(
            *[f'{{"choices":[{{"delta":{{"content":"{i}"}}}}]}}' for i in range(9)]
        )

    seen = []
    reply = stream_reply(
        Preset(),
        MESSAGES,
        on_delta=seen.append,
        transport=transport(handler),
        should_cancel=lambda: len(seen) >= 3,
    )
    assert len(seen) == 3
    assert reply == "012"


def test_fetch_models_returns_grouped_models():
    def handler(request):
        assert request.url.path.endswith("/v1/models")
        return httpx.Response(
            200, json={"data": [{"id": "a@q4"}, {"id": "a@q6"}, {"id": "b"}]}
        )

    assert fetch_models(Preset(), transport=transport(handler)) == {
        "a": ["q4", "q6"],
        "b": [],
    }


def test_the_v0_url_is_derived_from_the_v1_base_url():
    assert v0_url("http://host:1234/v1") == "http://host:1234/api/v0"
    assert v0_url("http://host:1234/openai/v1") == "http://host:1234/openai/api/v0"
    assert v0_url("http://host:1234") is None


def test_the_catalog_prefers_v0_so_vision_support_is_known():
    def handler(request):
        assert request.url.path == "/api/v0/models"
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": "qwen3.8-27b@q6_k_xl", "type": "vlm", "state": "loaded"},
                    {"id": "gpt-oss-20b", "type": "llm", "state": "not-loaded"},
                ]
            },
        )

    catalog = fetch_catalog(Preset(), transport=transport(handler))
    assert catalog["qwen3.8-27b"].vision is True
    assert catalog["qwen3.8-27b"].is_loaded("q6_k_xl")
    assert catalog["gpt-oss-20b"].vision is False


def test_a_server_without_v0_falls_back_to_v1():
    seen = []

    def handler(request):
        seen.append(request.url.path)
        if request.url.path == "/api/v0/models":
            return httpx.Response(404, text="not found")
        return httpx.Response(200, json={"data": [{"id": "llama@q4"}]})

    catalog = fetch_catalog(Preset(), transport=transport(handler))
    assert seen == ["/api/v0/models", "/v1/models"]
    assert catalog["llama"].vision is None
    assert catalog["llama"].quants == ["q4"]
    # /v1 says nothing about residency: vLLM serves only what it has loaded,
    # so "not loaded" would be a claim the server never made.
    assert catalog["llama"].is_loaded("q4") is None


def test_a_v0_that_returns_nonsense_falls_back_too():
    def handler(request):
        if request.url.path == "/api/v0/models":
            return httpx.Response(200, text="<html>not json</html>")
        return httpx.Response(200, json={"data": [{"id": "llama"}]})

    catalog = fetch_catalog(Preset(), transport=transport(handler))
    assert list(catalog) == ["llama"]


def test_the_model_list_is_asked_for_with_the_presets_own_token():
    seen = []

    def handler(request):
        seen.append((str(request.url), request.headers.get("authorization")))
        return httpx.Response(200, json={"data": []})

    fetch_catalog(
        Preset(base_url="http://other:1/v1", api_key="secret"),
        transport=transport(handler),
    )
    assert seen == [
        ("http://other:1/api/v0/models", "Bearer secret"),
        ("http://other:1/v1/models", "Bearer secret"),
    ]
