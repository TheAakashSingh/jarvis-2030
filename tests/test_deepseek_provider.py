"""DeepSeek chat provider: OpenAI-compatible payloads, streaming and key handling."""

import json

import httpx
import pytest

from jarvis_core.providers import DeepSeekProvider, ModelRequest


def _transport(handler):
    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_generate_sends_system_and_user_messages_with_bearer_key():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "hi there"}}]})

    provider = DeepSeekProvider("sk-test", transport=_transport(handler))
    result = await provider.generate(ModelRequest(prompt="hello", system="be brief"))
    assert result.text == "hi there" and result.provider == "deepseek"
    assert seen["auth"] == "Bearer sk-test"
    assert seen["body"]["messages"] == [
        {"role": "system", "content": "be brief"}, {"role": "user", "content": "hello"}]
    assert seen["body"]["model"] == "deepseek-flash"


@pytest.mark.asyncio
async def test_stream_yields_delta_chunks_until_done():
    sse = (
        'data: {"choices":[{"delta":{"content":"Hel"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"lo"}}]}\n\n'
        "data: [DONE]\n\n"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content)["stream"] is True
        return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})

    provider = DeepSeekProvider("sk-test", transport=_transport(handler))
    chunks = [c async for c in provider.stream(ModelRequest(prompt="x"))]
    assert "".join(chunks) == "Hello"


@pytest.mark.asyncio
async def test_health_reports_a_rejected_key_without_leaking_it():
    provider = DeepSeekProvider(
        "sk-secret-value", transport=_transport(lambda r: httpx.Response(401)))
    report = await provider.health()
    assert report["error"] == "api key rejected"
    assert "sk-secret-value" not in json.dumps(report)


def test_empty_key_is_refused():
    with pytest.raises(ValueError):
        DeepSeekProvider("")
