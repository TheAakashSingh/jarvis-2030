import json

import httpx
import pytest

from jarvis_core.config import Settings
from jarvis_core.providers import GeminiProvider, ModelRequest

KEY = "test-key-123"


def provider(handler):
    return GeminiProvider(KEY, "gemini-2.5-flash", transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
async def test_generate_sends_key_in_header_not_url_and_parses_text():
    seen = {}

    def handler(request):
        seen["url"], seen["key"] = str(request.url), request.headers["x-goog-api-key"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [
            {"text": "Hello "}, {"text": "there"}]}}]})

    out = await provider(handler).generate(ModelRequest(prompt="hi", system="be brief"))
    assert out.text == "Hello there" and out.provider == "gemini"
    assert KEY not in seen["url"] and seen["key"] == KEY
    assert seen["url"].endswith("models/gemini-2.5-flash:generateContent")
    assert seen["body"]["systemInstruction"]["parts"][0]["text"] == "be brief"


@pytest.mark.asyncio
async def test_stream_yields_chunks_from_sse():
    sse = ('data: {"candidates":[{"content":{"parts":[{"text":"a"}]}}]}\n\n'
           'data: not-json\n\n'
           'data: {"candidates":[{"content":{"parts":[{"text":"b"}]}}]}\n\n')

    def handler(request):
        assert request.url.params["alt"] == "sse"
        return httpx.Response(200, text=sse)

    chunks = [c async for c in provider(handler).stream(ModelRequest(prompt="x"))]
    assert chunks == ["a", "b"]


@pytest.mark.asyncio
async def test_health_reports_bad_key_unreachable_and_ok():
    assert (await provider(lambda r: httpx.Response(200, json={})).health())["model_installed"]
    bad = await provider(lambda r: httpx.Response(403, json={})).health()
    assert bad["error"] == "api key rejected" and KEY not in str(bad)

    def down(request):
        raise httpx.ConnectError("no route")

    assert (await provider(down).health())["reachable"] is False


@pytest.mark.asyncio
async def test_http_errors_do_not_leak_the_key():
    with pytest.raises(httpx.HTTPStatusError) as raised:
        await provider(lambda r: httpx.Response(429, json={})).generate(ModelRequest(prompt="x"))
    assert KEY not in str(raised.value)


def test_settings_require_a_key_for_gemini():
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        Settings(api_token="t" * 40, model_provider="gemini")
    with pytest.raises(ValueError, match="MODEL_PROVIDER"):
        Settings(api_token="t" * 40, model_provider="other")
    assert Settings(api_token="t" * 40, model_provider="gemini", gemini_api_key="k")
    with pytest.raises(ValueError):
        GeminiProvider("")
