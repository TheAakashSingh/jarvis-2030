import json
from collections.abc import AsyncIterator
from typing import Any, Protocol

import httpx
from pydantic import BaseModel


class ModelRequest(BaseModel):
    prompt: str
    system: str | None = None
    model: str | None = None
    temperature: float = 0.2


class ModelResponse(BaseModel):
    provider: str
    model: str
    text: str
    done: bool = True


class ModelProvider(Protocol):
    async def generate(self, request: ModelRequest) -> ModelResponse: ...

    def stream(self, request: ModelRequest) -> AsyncIterator[str]: ...

    async def health(self) -> dict[str, object]: ...


class OllamaProvider:
    """Small HTTP adapter for an Ollama-compatible /api/generate endpoint."""

    def __init__(self, base_url: str = "http://127.0.0.1:11434", model: str = "qwen2.5:3b",
                 timeout_seconds: float = 90.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_seconds = timeout_seconds

    def _payload(self, request: ModelRequest, stream: bool) -> dict[str, Any]:
        prompt = request.prompt
        if request.system:
            prompt = f"System instructions:\n{request.system}\n\nUser request:\n{prompt}"
        return {
            "model": request.model or self.model,
            "prompt": prompt,
            "stream": stream,
            "options": {"temperature": request.temperature},
        }

    async def stream(self, request: ModelRequest) -> AsyncIterator[str]:
        """Yield response text chunks as the local model produces them."""
        payload = self._payload(request, stream=True)
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            async with client.stream(
                "POST", f"{self.base_url}/api/generate", json=payload
            ) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line.strip():
                        continue
                    try:
                        data = json.loads(line)
                    except ValueError:
                        continue
                    chunk = str(data.get("response", ""))
                    if chunk:
                        yield chunk
                    if data.get("done"):
                        return

    async def health(self) -> dict[str, object]:
        """Report reachability and whether the configured model is installed."""
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                response = await client.get(f"{self.base_url}/api/tags")
                response.raise_for_status()
                names = [str(m.get("name", "")) for m in response.json().get("models", [])]
        except (httpx.HTTPError, ValueError) as exc:
            return {"provider": "ollama", "reachable": False, "model": self.model,
                    "model_installed": False, "error": type(exc).__name__}
        installed = any(n == self.model or n.split(":")[0] == self.model for n in names)
        return {"provider": "ollama", "reachable": True, "model": self.model,
                "model_installed": installed, "available_models": names[:20]}

    async def generate(self, request: ModelRequest) -> ModelResponse:
        selected_model = request.model or self.model
        payload = self._payload(request, stream=False)
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            response = await client.post(f"{self.base_url}/api/generate", json=payload)
            response.raise_for_status()
            data = response.json()
        return ModelResponse(provider="ollama", model=selected_model,
                             text=str(data.get("response", "")), done=bool(data.get("done", True)))


class GeminiProvider:
    """Google Gemini (Generative Language API) adapter.

    The API key travels in the `x-goog-api-key` header, never in the URL, so it cannot end up in
    access logs or exception text. NOTE: prompts and chat context leave this machine for Google;
    use Ollama when data must stay local.
    """

    BASE_URL = "https://generativelanguage.googleapis.com/v1beta"

    def __init__(self, api_key: str, model: str = "gemini-2.5-flash",
                 timeout_seconds: float = 90.0, base_url: str | None = None,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        if not api_key:
            raise ValueError("A Gemini API key is required")
        self._api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.base_url = (base_url or self.BASE_URL).rstrip("/")
        self._transport = transport

    def _client(self, timeout: float | None = None) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=timeout or self.timeout_seconds, transport=self._transport,
            headers={"x-goog-api-key": self._api_key})

    def _payload(self, request: ModelRequest) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": request.prompt}]}],
            "generationConfig": {"temperature": request.temperature},
        }
        if request.system:
            payload["systemInstruction"] = {"parts": [{"text": request.system}]}
        return payload

    @staticmethod
    def _text(data: dict[str, Any]) -> str:
        parts: list[str] = []
        for candidate in data.get("candidates", [])[:1]:
            for part in candidate.get("content", {}).get("parts", []):
                if isinstance(part.get("text"), str):
                    parts.append(part["text"])
        return "".join(parts)

    def _url(self, request: ModelRequest, action: str) -> str:
        return f"{self.base_url}/models/{request.model or self.model}:{action}"

    async def generate(self, request: ModelRequest) -> ModelResponse:
        async with self._client() as client:
            response = await client.post(self._url(request, "generateContent"),
                                         json=self._payload(request))
            response.raise_for_status()
            data = response.json()
        return ModelResponse(provider="gemini", model=request.model or self.model,
                             text=self._text(data))

    async def stream(self, request: ModelRequest) -> AsyncIterator[str]:
        async with self._client() as client:
            async with client.stream(
                "POST", self._url(request, "streamGenerateContent") + "?alt=sse",
                json=self._payload(request),
            ) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    try:
                        chunk = self._text(json.loads(line[5:].strip()))
                    except ValueError:
                        continue
                    if chunk:
                        yield chunk

    async def health(self) -> dict[str, object]:
        try:
            async with self._client(5.0) as client:
                response = await client.get(f"{self.base_url}/models/{self.model}")
            if response.status_code in (400, 401, 403):
                return {"provider": "gemini", "reachable": True, "model": self.model,
                        "model_installed": False, "error": "api key rejected"}
            response.raise_for_status()
        except httpx.HTTPError as exc:
            return {"provider": "gemini", "reachable": False, "model": self.model,
                    "model_installed": False, "error": type(exc).__name__}
        return {"provider": "gemini", "reachable": True, "model": self.model,
                "model_installed": True}


class DeepSeekProvider:
    """DeepSeek adapter (OpenAI-compatible chat completions).

    The key travels only in the `Authorization` header. Prompts and context leave this machine
    for DeepSeek, the same as with Gemini.
    """

    BASE_URL = "https://api.deepseek.com/v1"

    def __init__(self, api_key: str, model: str = "deepseek-flash",
                 timeout_seconds: float = 90.0, base_url: str | None = None,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        if not api_key:
            raise ValueError("A DeepSeek API key is required")
        self._api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.base_url = (base_url or self.BASE_URL).rstrip("/")
        self._transport = transport

    def _client(self, timeout: float | None = None) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=timeout or self.timeout_seconds, transport=self._transport,
            headers={"Authorization": f"Bearer {self._api_key}"})

    def _payload(self, request: ModelRequest, stream: bool) -> dict[str, Any]:
        messages: list[dict[str, str]] = []
        if request.system:
            messages.append({"role": "system", "content": request.system})
        messages.append({"role": "user", "content": request.prompt})
        return {
            "model": request.model or self.model,
            "messages": messages,
            "temperature": request.temperature,
            "stream": stream,
        }

    async def generate(self, request: ModelRequest) -> ModelResponse:
        async with self._client() as client:
            response = await client.post(f"{self.base_url}/chat/completions",
                                         json=self._payload(request, stream=False))
            response.raise_for_status()
            data = response.json()
        choices = data.get("choices") or [{}]
        text = str((choices[0].get("message") or {}).get("content") or "")
        return ModelResponse(provider="deepseek", model=request.model or self.model, text=text)

    async def stream(self, request: ModelRequest) -> AsyncIterator[str]:
        async with self._client() as client:
            async with client.stream(
                "POST", f"{self.base_url}/chat/completions",
                json=self._payload(request, stream=True),
            ) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    body = line[5:].strip()
                    if body == "[DONE]":
                        return
                    try:
                        data = json.loads(body)
                    except ValueError:
                        continue
                    choices = data.get("choices") or [{}]
                    chunk = str((choices[0].get("delta") or {}).get("content") or "")
                    if chunk:
                        yield chunk

    async def health(self) -> dict[str, object]:
        try:
            async with self._client(5.0) as client:
                response = await client.get(f"{self.base_url}/models")
            if response.status_code in (400, 401, 403):
                return {"provider": "deepseek", "reachable": True, "model": self.model,
                        "model_installed": False, "error": "api key rejected"}
            response.raise_for_status()
            ids = [str(m.get("id", "")) for m in response.json().get("data", [])]
        except (httpx.HTTPError, ValueError) as exc:
            return {"provider": "deepseek", "reachable": False, "model": self.model,
                    "model_installed": False, "error": type(exc).__name__}
        return {"provider": "deepseek", "reachable": True, "model": self.model,
                "model_installed": self.model in ids}
