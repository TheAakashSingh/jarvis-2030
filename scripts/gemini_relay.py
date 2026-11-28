#!/usr/bin/env python3
"""Loopback relay between local apps and the Gemini API.

Why: the EricTechPro desktop app only offers models from its built-in list. When that model is
overloaded (HTTP 503) it reports "couldn't reach the AI". This relay:

- listens on 127.0.0.1 only (never on a network interface);
- forwards only Gemini model calls under /v1beta/models/;
- swaps a retired or overloaded model name for a stable alias (see MODEL_REWRITES);
- retries 429/503 with backoff before any response bytes are sent;
- adds the real API key from .env, so local apps don't need to store it.

Run:  .venv/bin/python scripts/gemini_relay.py   (port 8099 by default, JARVIS_RELAY_PORT overrides)
"""

from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = "https://generativelanguage.googleapis.com"
ALLOWED_PREFIX = "/v1beta/models/"
RETRY_STATUSES = {429, 503}
RETRY_DELAYS = (2.0, 4.0, 8.0)
MODEL_REWRITES = {
    # The app only offers gemini-3.8-flash for chat; that model's free quota is small, so the
    # relay serves gemini-3.6-flash instead. Edit this map to change the model.
    "gemini-3.8-flash": "gemini-3.6-flash",
    "gemini-flash-latest": "gemini-3.6-flash",
    "gemini-2.5-flash": "gemini-3.6-flash",
}
HOP_BY_HOP = {"host", "content-length", "connection", "transfer-encoding", "x-goog-api-key",
              "authorization", "accept-encoding"}

app = FastAPI(title="JARVIS Gemini relay", docs_url=None, redoc_url=None, openapi_url=None)


def load_key() -> str:
    env = ROOT / ".env"
    for line in env.read_text().splitlines():
        if line.startswith("JARVIS_GEMINI_API_KEY="):
            return line.split("=", 1)[1].strip()
    raise RuntimeError("JARVIS_GEMINI_API_KEY is not set in .env")


API_KEY = load_key() if (ROOT / ".env").exists() else ""


def rewrite_path(path: str) -> str:
    for old, new in MODEL_REWRITES.items():
        path = re.sub(rf"models/{re.escape(old)}(?=[:/]|$)", f"models/{new}", path)
    return path


@app.api_route("/v1beta/{path:path}", methods=["GET", "POST"])
async def relay(path: str, request: Request) -> Response:
    full = f"/v1beta/{path}"
    if not full.startswith(ALLOWED_PREFIX):
        raise HTTPException(status_code=404)
    if not API_KEY:
        raise HTTPException(status_code=503, detail="relay has no API key")
    target = UPSTREAM + rewrite_path(full)
    query = request.url.query
    if query:
        target += "?" + query
    headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP_BY_HOP}
    headers["x-goog-api-key"] = API_KEY
    headers["accept-encoding"] = "identity"  # relay forwards decoded bytes
    body = await request.body()

    client = httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=10.0))
    try:
        for attempt in range(len(RETRY_DELAYS) + 1):
            upstream_request = client.build_request(request.method, target, headers=headers,
                                                    content=body)
            upstream = await client.send(upstream_request, stream=True)
            if upstream.status_code not in RETRY_STATUSES or attempt == len(RETRY_DELAYS):
                break
            await upstream.aclose()
            await asyncio.sleep(RETRY_DELAYS[attempt])
    except httpx.HTTPError:
        await client.aclose()
        raise HTTPException(status_code=502, detail="upstream unreachable") from None

    response_headers = {k: v for k, v in upstream.headers.items()
                        if k.lower() in {"content-type", "x-goog-request-id"}}

    async def stream_body():
        try:
            async for chunk in upstream.aiter_bytes():
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(stream_body(), status_code=upstream.status_code,
                             headers=response_headers)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("JARVIS_RELAY_PORT", "8099")))
