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


class OllamaProvider:
    """Small HTTP adapter for an Ollama-compatible /api/generate endpoint."""

    def __init__(self, base_url: str = "http://127.0.0.1:11434", model: str = "qwen2.5:3b",
                 timeout_seconds: float = 90.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_seconds = timeout_seconds

    async def generate(self, request: ModelRequest) -> ModelResponse:
        selected_model = request.model or self.model
        prompt = request.prompt
        if request.system:
            prompt = f"System instructions:\n{request.system}\n\nUser request:\n{prompt}"
        payload: dict[str, Any] = {
            "model": selected_model,
            "prompt": prompt,
            "stream": False,
            "options": {"temperature": request.temperature},
        }
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            response = await client.post(f"{self.base_url}/api/generate", json=payload)
            response.raise_for_status()
            data = response.json()
        return ModelResponse(provider="ollama", model=selected_model,
                             text=str(data.get("response", "")), done=bool(data.get("done", True)))
