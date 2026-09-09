import httpx
import pytest

from overlai.chat import fetch_models, stream_reply
from overlai.config import Config
from overlai.stream import BackendError

MESSAGES = [{"role": "user", "content": "hi"}]


def sse(*payloads):
    body = "".join(f"data: {p}\n\n" for p in payloads) + "data: [DONE]\n\n"
    return httpx.Response(200, text=body)


def transport(handler):
    return httpx.MockTransport(handler)


def collect(handler, config=None, **kwargs):
    seen = []
    reply = stream_reply(
        config or Config(),
        MESSAGES,
        api_key="tok",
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

    collect(handler, Config(model="gemma-4-31b-it", quant="", max_tokens=64))
    assert captured["model"] == "gemma-4-31b-it"
    assert captured["temperature"] == pytest.approx(0.3)
    assert captured["max_tokens"] == 64
    assert captured["stream"] is True
    assert captured["auth"] == "Bearer tok"
    assert captured["url"].endswith("/v1/chat/completions")


def test_thinking_is_disabled_at_the_request_level_by_default():
    captured = {}

    def handler(request):
        captured.update(__import__("json").loads(request.read()))
        return sse('{"choices":[{"delta":{"content":"x"}}]}')

    collect(handler, Config(thinking=False))
    assert captured["chat_template_kwargs"] == {"enable_thinking": False}


def test_enabling_thinking_asks_the_server_for_it():
    captured = {}

    def handler(request):
        captured.update(__import__("json").loads(request.read()))
        return sse('{"choices":[{"delta":{"content":"x"}}]}')

    collect(handler, Config(thinking=True))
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
        return sse(*[f'{{"choices":[{{"delta":{{"content":"{i}"}}}}]}}' for i in range(9)])

    seen = []
    reply = stream_reply(
        Config(),
        MESSAGES,
        api_key="tok",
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

    assert fetch_models(Config(), api_key="tok", transport=transport(handler)) == {
        "a": ["q4", "q6"],
        "b": [],
    }
